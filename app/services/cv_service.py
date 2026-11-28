import base64
import hashlib
import os
import threading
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
from app.services.onboarding_service import DomainError

# Model chính thức từ OpenCV Zoo (ONNX nhẹ, chạy CPU nhanh)
YUNET_URL = "https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx"
SFACE_URL = "https://github.com/opencv/opencv_zoo/raw/main/models/face_recognition_sface/face_recognition_sface_2021dec.onnx"

_MODEL_LOCK = threading.Lock()
_DETECTOR: cv2.FaceDetectorYN | None = None
_RECOGNIZER: cv2.FaceRecognizerSF | None = None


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

    # 4. Kiểm tra chuyển động vi mô giữa 2 frame liên tiếp (chống ảnh tĩnh)
    if prev_img is not None and prev_img.shape[:2] == img.shape[:2]:
        prev_crop = prev_img[y : min(ih, y + h), x : min(iw, x + w)]
        if prev_crop.size > 0:
            prev_gray = cv2.resize(cv2.cvtColor(prev_crop, cv2.COLOR_BGR2GRAY), (128, 128))
            diff = float(np.abs(resized.astype(np.float32) - prev_gray.astype(np.float32)).mean())
            # Nếu 2 frame gần như đóng băng tuyệt đối (diff < 0.35) -> nghi ảnh tĩnh / video loop đứng hình
            if diff < 0.35:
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


def identify_face_in_db(
    db: Session,
    *,
    image_bytes: bytes,
    prev_image_bytes: bytes | None = None,
    model_version: str = "sface_2021dec",
) -> dict:
    """
    Luồng 2 CV thật:
    - Phát hiện mặt + kiểm tra sống (liveness)
    - Giải mã các vector active trong DB và so khớp Cosine bằng SFace
    - Nếu người lạ hoặc nghi giả: lưu ảnh tạm vào storage/strangers/ để tự xóa sau N ngày
    """
    img = decode_image_bytes(image_bytes)
    prev_img = decode_image_bytes(prev_image_bytes) if prev_image_bytes else None

    h, w = img.shape[:2]
    detector, recognizer = _get_models(w, h)
    _, faces = detector.detect(img)
    if faces is None or len(faces) == 0:
        raise DomainError("Không phát hiện khuôn mặt trong ảnh camera.")

    best_face = max(faces, key=lambda f: float(f[2] * f[3]))
    liveness = evaluate_liveness(img, best_face, prev_img=prev_img)
    is_live = liveness >= settings.liveness_threshold

    aligned = recognizer.alignCrop(img, best_face)
    probe_vec = recognizer.feature(aligned)

    rows = db.execute(
        select(FaceVector, Employee)
        .join(Employee, FaceVector.employee_id == Employee.id)
        .where(
            FaceVector.is_active.is_(True),
            FaceVector.model_version == model_version,
            Employee.status == EmploymentStatus.ACTIVE,
        )
    ).all()

    best_emp: Employee | None = None
    best_score = -1.0
    for fv, emp in rows:
        db_vec = decrypt_vector(fv.encrypted_vector)
        score = float(recognizer.match(probe_vec, db_vec, cv2.FaceRecognizerSF_FR_COSINE))
        if score > best_score:
            best_score = score
            best_emp = emp

    matched = best_emp is not None and best_score >= settings.face_match_threshold
    snapshot_path: str | None = None
    if not is_live or not matched:
        out_dir = Path(settings.stranger_snapshot_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        fname = f"{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:8]}.jpg"
        fpath = out_dir / fname
        cv2.imwrite(str(fpath), img)
        snapshot_path = str(fpath)

    return {
        "employee_id": best_emp.id if matched else None,
        "employee_name": best_emp.full_name if matched else None,
        "liveness_score": Decimal(f"{liveness:.4f}"),
        "match_confidence": Decimal(f"{max(0.0, best_score):.4f}"),
        "is_live_human": is_live,
        "snapshot_path": snapshot_path,
        "face_box": [int(v) for v in best_face[:4]],
    }
