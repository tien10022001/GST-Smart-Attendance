import base64
import hashlib
import os
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import cv2
import httpx
import numpy as np
from cryptography.fernet import Fernet
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.enums import EmploymentStatus
from app.models.org import Employee, FaceVector
from app.services import policy_service
from app.services.onboarding_service import DomainError

# Model chính thức từ OpenCV Zoo (ONNX nhẹ, chạy CPU nhanh)
YUNET_URL = "https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx"
SFACE_URL = "https://github.com/opencv/opencv_zoo/raw/main/models/face_recognition_sface/face_recognition_sface_2021dec.onnx"

_MODEL_LOCK = threading.Lock()
_VECTOR_CACHE_LOCK = threading.Lock()
_CACHE_EPOCH = 0
_VECTOR_CACHE: dict[tuple[int, str], tuple[int, int, list[tuple[uuid.UUID, str]], np.ndarray | None]] = {}
_DETECTOR: cv2.FaceDetectorYN | None = None
_RECOGNIZER: cv2.FaceRecognizerSF | None = None


def invalidate_vector_cache() -> None:
    """Xóa cache vector trên RAM mỗi khi có đăng ký, đặt lại mặt hoặc nghỉ việc."""
    global _CACHE_EPOCH
    with _VECTOR_CACHE_LOCK:
        _CACHE_EPOCH += 1
        _VECTOR_CACHE.clear()


def _get_fernet() -> Fernet:
    """Lấy Fernet cipher (AES-128-CBC + HMAC-SHA256) để mã hóa face vector trước khi lưu DB."""
    key = settings.face_encryption_key.strip()
    if key:
        return Fernet(key.encode("utf-8"))

    key_file = Path(settings.cv_models_dir) / ".local_fernet.key"
    key_file.parent.mkdir(parents=True, exist_ok=True)
    if key_file.exists():
        return Fernet(key_file.read_bytes().strip())
    generated = Fernet.generate_key()
    key_file.write_bytes(generated)
    return Fernet(generated)


def encrypt_vector(vec: np.ndarray) -> bytes:
    raw_bytes = vec.astype(np.float32).tobytes()
    return _get_fernet().encrypt(raw_bytes)


def decrypt_vector(token: bytes) -> np.ndarray:
    raw_bytes = _get_fernet().decrypt(token)
    return np.frombuffer(raw_bytes, dtype=np.float32).reshape(1, -1)


def encrypt_secret(plaintext: str) -> str:
    """Mã hóa chuỗi bí mật (VD: API Key) bằng Fernet để lưu an toàn trong DB."""
    return _get_fernet().encrypt(plaintext.encode("utf-8")).decode("utf-8")


def decrypt_secret(ciphertext: str) -> str:
    """Giải mã chuỗi bí mật đã lưu bằng Fernet."""
    return _get_fernet().decrypt(ciphertext.encode("utf-8")).decode("utf-8")


def _download_file(url: str, dest: Path) -> None:
    tmp = dest.with_suffix(".tmp")
    with httpx.Client(follow_redirects=True, timeout=60.0) as client:
        with client.stream("GET", url) as resp:
            resp.raise_for_status()
            with tmp.open("wb") as f:
                for chunk in resp.iter_bytes(chunk_size=1024 * 256):
                    f.write(chunk)
    tmp.replace(dest)


def ensure_cv_models() -> tuple[Path, Path]:
    models_dir = Path(settings.cv_models_dir)
    models_dir.mkdir(parents=True, exist_ok=True)
    yunet_path = models_dir / "face_detection_yunet_2023mar.onnx"
    sface_path = models_dir / "face_recognition_sface_2021dec.onnx"

    if not yunet_path.exists() or yunet_path.stat().st_size < 10_000:
        _download_file(YUNET_URL, yunet_path)
    if not sface_path.exists() or sface_path.stat().st_size < 1_000_000:
        _download_file(SFACE_URL, sface_path)
    return yunet_path, sface_path


def _get_models(img_w: int, img_h: int) -> tuple[cv2.FaceDetectorYN, cv2.FaceRecognizerSF]:
    global _DETECTOR, _RECOGNIZER
    with _MODEL_LOCK:
        yunet_path, sface_path = ensure_cv_models()
        if _DETECTOR is None:
            _DETECTOR = cv2.FaceDetectorYN.create(
                str(yunet_path), "", (img_w, img_h), score_threshold=0.75, nms_threshold=0.3, top_k=5
            )
        else:
            _DETECTOR.setInputSize((img_w, img_h))
        if _RECOGNIZER is None:
            _RECOGNIZER = cv2.FaceRecognizerSF.create(str(sface_path), "")
        return _DETECTOR, _RECOGNIZER


def decode_image_bytes(image_bytes: bytes) -> np.ndarray:
    arr = np.frombuffer(image_bytes, dtype=np.uint8)
    img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if img is None:
        raise DomainError("Dữ liệu ảnh không hợp lệ (không giải mã được JPEG/PNG).")
    return img


def evaluate_liveness(
    img: np.ndarray,
    face_box: np.ndarray,
    prev_img: np.ndarray | None = None,
) -> float:
    """
    Kiểm tra người thật (anti-spoofing đa tín hiệu):
    1. Độ sắc nét kết cấu da (Laplacian variance) -> loại ảnh mờ/ảnh chụp lại độ phân giải thấp.
    2. Phân tích phổ tần số cao FFT -> phát hiện lưới moiré màn hình điện thoại/laptop.
    3. Độ bão hòa màu HSV -> ảnh in đen trắng hoặc màn hình lóa sáng bất thường.
    4. Chuyển động vi mô giữa 2 frame liên tiếp (nếu camera gửi cặp frame).
    """
    x, y, w, h = [max(0, int(v)) for v in face_box[:4]]
    ih, iw = img.shape[:2]
    crop = img[y : min(ih, y + h), x : min(iw, x + w)]
    if crop.size == 0:
        return 0.0

    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    resized = cv2.resize(gray, (128, 128))

    # 1. Laplacian sharpness (thường ảnh thật > 40-80, ảnh in mờ < 25)
    lap_var = float(cv2.Laplacian(resized, cv2.CV_64F).var())
    sharp_score = min(1.0, lap_var / 90.0)

    # 2. FFT kiểm tra nhiễu tuần hoàn cao tần của màn hình (moiré)
    f = np.fft.fftshift(np.fft.fft2(resized.astype(np.float32)))
    mag = np.log1p(np.abs(f))
    center = mag[48:80, 48:80].mean()
    outer_ring = mag.mean()
    freq_ratio = float(outer_ring / (center + 1e-6))
    screen_penalty = 0.25 if freq_ratio > 0.78 else 0.0

    # 3. Colorfulness / HSV saturation
    hsv = cv2.cvtColor(cv2.resize(crop, (128, 128)), cv2.COLOR_BGR2HSV)
    sat_std = float(hsv[:, :, 1].std())
    color_score = min(1.0, sat_std / 22.0)

    score = 0.55 * sharp_score + 0.45 * color_score - screen_penalty

    # 4. Kiểm tra chuyển động vi mô giữa 2 frame liên tiếp (nới vùng xám nếu ảnh tĩnh có chất lượng da tốt)
    if prev_img is not None and prev_img.shape[:2] == img.shape[:2]:
        prev_crop = prev_img[y : min(ih, y + h), x : min(iw, x + w)]
        if prev_crop.size > 0:
            prev_gray = cv2.resize(cv2.cvtColor(prev_crop, cv2.COLOR_BGR2GRAY), (128, 128))
            diff = float(np.abs(resized.astype(np.float32) - prev_gray.astype(np.float32)).mean())
            if diff < 0.35:
                if sharp_score >= 0.55 and screen_penalty == 0.0 and color_score >= 0.55:
                    score = min(score, 0.50)  # Vùng xám -> gợi ý nhích đầu nhẹ thay vì kết luận spoof ngay
                else:
                    score *= 0.45
            elif 0.5 <= diff <= 25.0:
                score = min(1.0, score + 0.15)

    return round(max(0.0, min(1.0, score)), 4)


def extract_face_embedding(image_bytes: bytes, *, require_single_face: bool = True) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Phát hiện khuôn mặt bằng YuNet và trích xuất vector SFace 128-D."""
    img = decode_image_bytes(image_bytes)
    h, w = img.shape[:2]
    detector, recognizer = _get_models(w, h)

    _, faces = detector.detect(img)
    if faces is None or len(faces) == 0:
        raise DomainError("Không phát hiện khuôn mặt nào trong khung hình.")
    if require_single_face and len(faces) > 1:
        raise DomainError("Phát hiện nhiều hơn 1 khuôn mặt khi đăng ký. Vui lòng chỉ đứng một người trước camera.")

    # Lấy khuôn mặt có diện tích lớn nhất (người đứng gần cổng nhất)
    best_face = max(faces, key=lambda f: float(f[2] * f[3]))
    aligned = recognizer.alignCrop(img, best_face)
    feature = recognizer.feature(aligned)
    return img, best_face, feature


def extract_centroid_embedding(
    images_bytes: list[bytes], *, require_single_face: bool = True
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Chụp nhiều frame (VD 3 frame), trích vector SFace và lấy trung bình chuẩn hóa L2 (Centroid)."""
    if not images_bytes:
        raise DomainError("Thiếu dữ liệu ảnh đăng ký.")
    feats: list[np.ndarray] = []
    first_img = first_box = None
    for idx, b in enumerate(images_bytes):
        img, box, feat = extract_face_embedding(b, require_single_face=require_single_face)
        if idx == 0:
            first_img, first_box = img, box
        feats.append(feat.astype(np.float32).reshape(-1))
    mean_vec = np.mean(np.stack(feats, axis=0), axis=0, keepdims=True)
    norm = float(np.linalg.norm(mean_vec))
    if norm > 0:
        mean_vec = mean_vec / norm
    return first_img, first_box, mean_vec


def _get_cached_face_matrix(db: Session, model_version: str) -> tuple[list[tuple[uuid.UUID, str]], np.ndarray | None]:
    """Lấy ma trận vector L2-normalized đã giải mã từ RAM cache (chỉ giải mã khi cache miss)."""
    from sqlalchemy import func

    bind_id = id(db.get_bind())
    active_count = int(
        db.scalar(
            select(func.count(FaceVector.id))
            .join(Employee, FaceVector.employee_id == Employee.id)
            .where(
                FaceVector.is_active.is_(True),
                FaceVector.model_version == model_version,
                Employee.status == EmploymentStatus.ACTIVE,
            )
        )
        or 0
    )
    key = (bind_id, model_version)
    with _VECTOR_CACHE_LOCK:
        cached = _VECTOR_CACHE.get(key)
        if cached and cached[0] == _CACHE_EPOCH and cached[1] == active_count:
            return cached[2], cached[3]

    rows = db.execute(
        select(FaceVector, Employee)
        .join(Employee, FaceVector.employee_id == Employee.id)
        .where(
            FaceVector.is_active.is_(True),
            FaceVector.model_version == model_version,
            Employee.status == EmploymentStatus.ACTIVE,
        )
    ).all()

    meta: list[tuple[uuid.UUID, str]] = []
    vecs: list[np.ndarray] = []
    for fv, emp in rows:
        vec = decrypt_vector(fv.encrypted_vector).astype(np.float32).reshape(-1)
        norm = float(np.linalg.norm(vec))
        if norm > 0:
            vec = vec / norm
        meta.append((emp.id, emp.full_name))
        vecs.append(vec)

    matrix = np.stack(vecs, axis=0) if vecs else None
    with _VECTOR_CACHE_LOCK:
        _VECTOR_CACHE[key] = (_CACHE_EPOCH, active_count, meta, matrix)
    return meta, matrix


def identify_face_in_db(
    db: Session,
    *,
    image_bytes: bytes,
    prev_image_bytes: bytes | None = None,
    model_version: str = "sface_2021dec",
    target_employee_code: str | None = None,
) -> dict:
    """
    Luồng 2 CV thật:
    - Phát hiện mặt + kiểm tra sống (liveness)
    - Tra cứu qua ma trận RAM cache chuẩn hóa L2 (hỗ trợ 1:N hoặc xác thực 1:1 theo target_employee_code)
    - Kiểm tra biên độ Top-1 vs Top-2 để chống nhận nhầm người giống nhau
    """
    t0 = time.perf_counter()
    img = decode_image_bytes(image_bytes)
    prev_img = decode_image_bytes(prev_image_bytes) if prev_image_bytes else None

    h, w = img.shape[:2]
    detector, recognizer = _get_models(w, h)
    _, faces = detector.detect(img)
    if faces is None or len(faces) == 0:
        raise DomainError("Không phát hiện khuôn mặt trong ảnh camera.")

    best_face = max(faces, key=lambda f: float(f[2] * f[3]))
    liveness = evaluate_liveness(img, best_face, prev_img=prev_img)
    liveness_thr = policy_service.get_float(db, "liveness_threshold")
    gray_min = policy_service.get_float(db, "liveness_gray_zone_min")
    match_thr = policy_service.get_float(db, "face_match_threshold")
    margin_thr = policy_service.get_float(db, "face_margin_threshold")

    is_live = liveness >= liveness_thr
    liveness_gray_zone = gray_min <= liveness < liveness_thr

    aligned = recognizer.alignCrop(img, best_face)
    probe_raw = recognizer.feature(aligned)
    probe_vec = probe_raw.astype(np.float32).reshape(-1)
    pnorm = float(np.linalg.norm(probe_vec))
    if pnorm > 0:
        probe_vec = probe_vec / pnorm

    target_emp_id: uuid.UUID | None = None
    if target_employee_code and target_employee_code.strip():
        target_emp = db.scalar(
            select(Employee).where(
                Employee.employee_code == target_employee_code.strip().upper(),
                Employee.status == EmploymentStatus.ACTIVE,
            )
        )
        if not target_emp:
            raise DomainError(f"Không tìm thấy nhân viên active '{target_employee_code}'.")
        target_emp_id = target_emp.id

    meta, matrix = _get_cached_face_matrix(db, model_version)
    emp_best: dict[uuid.UUID, tuple[str, float]] = {}

    if matrix is not None and len(meta) > 0:
        # Cho phép dùng recognizer.match khi test monkeypatch recognizer, ngược lại nhân ma trận RAM siêu nhanh
        use_fast_dot = type(recognizer).__name__ == "FaceRecognizerSF"
        if use_fast_dot:
            scores = matrix @ probe_vec
            for idx, (eid, ename) in enumerate(meta):
                if target_emp_id and eid != target_emp_id:
                    continue
                sc = float(scores[idx])
                prev = emp_best.get(eid)
                if prev is None or sc > prev[1]:
                    emp_best[eid] = (ename, sc)
        else:
            for idx, (eid, ename) in enumerate(meta):
                if target_emp_id and eid != target_emp_id:
                    continue
                sc = float(recognizer.match(probe_raw, matrix[idx : idx + 1], cv2.FaceRecognizerSF_FR_COSINE))
                prev = emp_best.get(eid)
                if prev is None or sc > prev[1]:
                    emp_best[eid] = (ename, sc)

    ranked = sorted(((eid, name, sc) for eid, (name, sc) in emp_best.items()), key=lambda x: x[2], reverse=True)
    best_id, best_name, best_score = ranked[0] if ranked else (None, None, -1.0)
    second_score = ranked[1][2] if len(ranked) >= 2 else None
    score_margin = round(best_score - second_score, 4) if second_score is not None else None

    is_ambiguous = bool(
        not target_emp_id
        and best_id is not None
        and best_score >= match_thr
        and second_score is not None
        and (best_score - second_score) < margin_thr
    )
    matched = best_id is not None and best_score >= match_thr and not is_ambiguous

    snapshot_path: str | None = None
    if not is_live or not matched:
        out_dir = Path(settings.stranger_snapshot_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        fname = f"{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:8]}.jpg"
        fpath = out_dir / fname
        cv2.imwrite(str(fpath), img)
        snapshot_path = str(fpath)

    processing_ms = round((time.perf_counter() - t0) * 1000.0, 1)
    return {
        "employee_id": best_id if matched else None,
        "employee_name": best_name if matched else None,
        "liveness_score": Decimal(f"{liveness:.4f}"),
        "match_confidence": Decimal(f"{max(0.0, best_score):.4f}"),
        "top2_confidence": Decimal(f"{max(0.0, second_score):.4f}") if second_score is not None else None,
        "score_margin": Decimal(f"{score_margin:.4f}") if score_margin is not None else None,
        "is_ambiguous": is_ambiguous,
        "is_live_human": is_live,
        "liveness_gray_zone": liveness_gray_zone,
        "processing_ms": processing_ms,
        "snapshot_path": snapshot_path,
        "face_box": [int(v) for v in best_face[:4]],
    }
