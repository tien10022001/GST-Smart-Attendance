import React, { useState, useEffect, useRef } from 'react';
import {
  Wifi,
  WifiOff,
  ScanFace,
  CheckCircle2,
  Clock,
  AlertTriangle,
  XCircle,
  Camera,
  UserPlus,
  Copy,
} from 'lucide-react';
import { Modal } from './UiPrimitives.jsx';

export default function KioskScreen({ onExit, addToast }) {
  const [now, setNow] = useState(new Date());
  const [isOffline, setIsOffline] = useState(!navigator.onLine);
  const [offlineQueue, setOfflineQueue] = useState(() => {
    try {
      return JSON.parse(localStorage.getItem('gst_kiosk_queue') || '[]');
    } catch {
      return [];
    }
  });
  const [scanState, setScanState] = useState('idle'); // idle | success | duplicate | spoof | fail
  const [scanDetail, setScanDetail] = useState({ name: '', time: '', sub: '' });
  const [techStats, setTechStats] = useState({ liveness: 0, cosine: 0, margin: 0, ms: 0 });
  const [devices, setDevices] = useState([]);
  const [selectedDevice, setSelectedDevice] = useState('');
  const [policyCfg, setPolicyCfg] = useState({
    default_shift_start: '',
    default_shift_end: '',
    liveness_threshold: 0,
    face_match_threshold: 0,
    face_margin_threshold: 0,
    scan_dedup_minutes: 0,
  });

  const [showFaceZalo, setShowFaceZalo] = useState(false);
  const [regMode, setRegMode] = useState('existing'); // 'existing' | 'new'
  const [consentChecked, setConsentChecked] = useState(false);
  const [regCode, setRegCode] = useState('');
  const [regName, setRegName] = useState('');
  const [regPass, setRegPass] = useState('');
  const [regBusy, setRegBusy] = useState(false);
  const [zaloResult, setZaloResult] = useState(null);
  const [cameraReady, setCameraReady] = useState(false);

  const videoRef = useRef(null);
  const canvasRef = useRef(null);
  const prevFrameRef = useRef(null);

  useEffect(() => {
    const timer = setInterval(() => setNow(new Date()), 1000);
    return () => clearInterval(timer);
  }, []);

  useEffect(() => {
    fetch('/api/v1/attendance/devices')
      .then((r) => (r.ok ? r.json() : []))
      .then((list) => {
        if (list.length) {
          setDevices(list);
          setSelectedDevice(list[0].device_code);
        }
      })
      .catch(() => {});
    fetch('/api/v1/auth/client-config')
      .then((r) => (r.ok ? r.json() : null))
      .then((cfg) => {
        if (cfg) setPolicyCfg((p) => ({ ...p, ...cfg }));
      })
      .catch(() => {});
  }, []);

  useEffect(() => {
    const sendHb = () => {
      if (isOffline) return;
      fetch('/api/v1/attendance/heartbeat', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ device_code: selectedDevice }),
      }).catch(() => {});
    };
    sendHb();
    const hbTimer = setInterval(sendHb, 30000);
    return () => clearInterval(hbTimer);
  }, [selectedDevice, isOffline]);

  useEffect(() => {
    let stream = null;
    if (navigator.mediaDevices && navigator.mediaDevices.getUserMedia) {
      navigator.mediaDevices
        .getUserMedia({ video: { facingMode: 'user', width: 640, height: 480 } })
        .then((s) => {
          stream = s;
          if (videoRef.current) {
            videoRef.current.srcObject = s;
            setCameraReady(true);
          }
        })
        .catch(() => setCameraReady(false));
    }
    return () => {
      if (stream) stream.getTracks().forEach((t) => t.stop());
    };
  }, []);

  const captureFrameB64 = () => {
    if (!videoRef.current || !canvasRef.current || !cameraReady) return null;
    const ctx = canvasRef.current.getContext('2d');
    canvasRef.current.width = 480;
    canvasRef.current.height = 360;
    ctx.drawImage(videoRef.current, 0, 0, 480, 360);
    return canvasRef.current.toDataURL('image/jpeg', 0.85);
  };

  const triggerScanResult = (mode, detail = {}) => {
    setScanState(mode);
    setScanDetail(detail);
    setTimeout(() => setScanState('idle'), 3200);
  };

  const handleRealCameraScan = async () => {
    const imgB64 = captureFrameB64();
    if (!imgB64) {
      addToast('Chưa bật được camera trình duyệt — dùng nút PIN/Thẻ hoặc kiểm tra quyền camera.', 'warning');
      return;
    }
    const eventId = `kiosk-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`;
    const payload = {
      device_code: selectedDevice,
      image_b64: imgB64,
      prev_image_b64: prevFrameRef.current,
      client_event_id: eventId,
      device_time: new Date().toISOString(),
      is_offline_sync: false,
    };
    prevFrameRef.current = imgB64;

    if (isOffline) {
      const nextQ = [...offlineQueue, payload];
      setOfflineQueue(nextQ);
      localStorage.setItem('gst_kiosk_queue', JSON.stringify(nextQ));
      triggerScanResult('success', {
        name: 'Đang lưu ngoại tuyến',
        time: now.toTimeString().slice(0, 5),
        sub: `Đã xếp vào hàng đợi offline (${nextQ.length} bản ghi)`,
      });
      return;
    }

    try {
      const res = await fetch('/api/v1/attendance/camera-frame', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      const data = await res.json();
      setTechStats({
        liveness: Number(data.liveness_score || 0).toFixed(2),
        cosine: Number(data.match_confidence || 0).toFixed(2),
        margin: Number(data.score_margin || 0).toFixed(2),
        ms: data.processing_ms || 0,
      });
      if (data.accepted) {
        if (data.is_suppressed_dup) {
          triggerScanResult('duplicate', {
            name: `Đã ghi nhận (${data.employee_code || 'NV'})`,
            time: now.toTimeString().slice(0, 5),
            sub: `Hệ thống giữ lượt hợp lệ đầu tiên (gộp quét ${policyCfg.scan_dedup_minutes} phút)`,
          });
        } else {
          triggerScanResult('success', {
            name: data.employee_name || data.employee_code || 'Nhân viên',
            time: now.toTimeString().slice(0, 5),
            sub: 'Xác thực khuôn mặt thành công',
          });
        }
      } else if (data.reason === 'spoof_suspected') {
        triggerScanResult('spoof', { sub: data.message || 'Vui lòng quay nhẹ đầu hoặc dùng mã PIN' });
      } else {
        triggerScanResult('fail', { sub: data.message || 'Chưa nhận diện được khuôn mặt trong CSDL' });
      }
    } catch {
      addToast('Không kết nối được máy chủ chấm công.', 'error');
    }
  };

  const syncOfflineQueue = async () => {
    if (!offlineQueue.length) return;
    let synced = 0;
    for (const item of offlineQueue) {
      try {
        const res = await fetch('/api/v1/attendance/camera-frame', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ ...item, is_offline_sync: true }),
        });
        if (res.ok) synced++;
      } catch {
        break;
      }
    }
    if (synced > 0) {
      const rem = offlineQueue.slice(synced);
      setOfflineQueue(rem);
      localStorage.setItem('gst_kiosk_queue', JSON.stringify(rem));
      addToast(`Đã đồng bộ ${synced} bản ghi chấm công ngoại tuyến.`, 'success');
    }
  };

  const handleFaceAndZaloRegister = async ({ doFace = true, doZalo = true }) => {
    if (!regCode.trim() || !regPass.trim()) {
      addToast('Nhập đầy đủ Mã nhân viên và Mật khẩu.', 'warning');
      return;
    }
    if (regMode === 'new' && !regName.trim()) {
      addToast('Nhập Họ và tên cho nhân viên mới.', 'warning');
      return;
    }
    if (doFace && !consentChecked) {
      addToast('Vui lòng tích đồng ý xử lý dữ liệu sinh trắc học.', 'warning');
      return;
    }
    setRegBusy(true);
    try {
      let token = '';
      if (regMode === 'new') {
        const regRes = await fetch('/api/v1/auth/register', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            employee_code: regCode.trim(),
            full_name: regName.trim(),
            password: regPass,
          }),
        });
        const regData = await regRes.json();
        if (!regRes.ok) throw new Error(regData.detail || 'Đăng ký tài khoản thất bại.');
        token = regData.access_token;
      } else {
        const loginRes = await fetch('/api/v1/auth/login', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            employee_code: regCode.trim(),
            password: regPass,
          }),
        });
        const loginData = await loginRes.json();
        if (!loginRes.ok) throw new Error(loginData.detail || 'Sai mã nhân viên hoặc mật khẩu.');
        token = loginData.access_token;
      }

      const hdr = { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` };

      if (doFace) {
        const snap = captureFrameB64();
        if (!snap) throw new Error('Camera chưa sẵn sàng để chụp khuôn mặt.');
        await fetch('/api/v1/onboarding/consent', {
          method: 'POST',
          headers: hdr,
          body: JSON.stringify({ consent_version: 'v1.0', document_hash: `nd13-${regCode.trim()}` }),
        });
        const fRes = await fetch('/api/v1/onboarding/register-face-image', {
          method: 'POST',
          headers: hdr,
          body: JSON.stringify({ image_b64: snap }),
        });
        if (!fRes.ok) {
          const fErr = await fRes.json();
          throw new Error(fErr.detail || 'Không trích xuất được khuôn mặt từ camera.');
        }
      }

      if (doZalo) {
        const zRes = await fetch('/api/v1/onboarding/zalo-token', {
          method: 'POST',
          headers: hdr,
        });
        const zData = await zRes.json();
        if (!zRes.ok) throw new Error(zData.detail || 'Không tạo được mã liên kết Zalo.');
        setZaloResult(zData);
      }

      if (doFace && doZalo) {
        addToast('Đã đăng ký khuôn mặt và tạo mã liên kết Zalo.', 'success');
      } else if (doFace) {
        addToast('Đã đăng ký khuôn mặt thành công.', 'success');
        setShowFaceZalo(false);
        setConsentChecked(false);
        setRegPass('');
      } else {
        addToast('Đã tạo mã liên kết Zalo.', 'success');
      }
    } catch (err) {
      addToast(err.message, 'error');
    } finally {
      setRegBusy(false);
    }
  };

  const curDev = devices.find((d) => d.device_code === selectedDevice);
  const timeStr = now.toTimeString().slice(0, 8);
  const dateStr = now.toLocaleDateString('vi-VN', { day: '2-digit', month: '2-digit', year: 'numeric' });

  return (
    <div className="min-h-screen bg-slate-50 text-slate-900 flex flex-col">
      <header className="px-6 py-4 bg-white border-b border-slate-200 flex items-center justify-between gap-4 shadow-2xs">
        <div className="flex items-center gap-3">
          <div className="w-8 h-8 rounded-lg bg-orange-600 text-white font-bold text-xs flex items-center justify-center">
            GST
          </div>
          <div>
            <div className="text-sm font-semibold text-slate-900">
              {curDev ? curDev.name : selectedDevice} · Ca {policyCfg.default_shift_start} – {policyCfg.default_shift_end}
            </div>
            <div className="flex items-center gap-2 text-xs mt-0.5">
              {isOffline ? (
                <span className="inline-flex items-center gap-1 text-amber-600 font-medium">
                  <WifiOff className="w-3.5 h-3.5" /> Ngoại tuyến · Hàng đợi: {offlineQueue.length}
                </span>
              ) : (
                <span className="inline-flex items-center gap-1 text-emerald-600 font-medium">
                  <Wifi className="w-3.5 h-3.5" /> Trực tuyến · Camera {cameraReady ? 'Sẵn sàng' : 'Dự phòng'}
                </span>
              )}
            </div>
          </div>
        </div>

        <div className="flex items-center gap-4">
          <div className="text-right">
            <div className="text-2xl font-semibold tracking-tight tabular-nums text-slate-900">{timeStr}</div>
            <div className="text-[11px] text-slate-500 tabular-nums">{dateStr}</div>
          </div>
        </div>
      </header>

      <main className="flex-1 flex flex-col items-center justify-center p-6">
        <div className="relative w-full max-w-2xl aspect-[16/10] rounded-2xl bg-slate-200 border border-slate-300 overflow-hidden flex items-center justify-center shadow-lg">
          <video
            ref={videoRef}
            autoPlay
            playsInline
            muted
            className={`absolute inset-0 w-full h-full object-cover ${cameraReady ? 'opacity-100' : 'opacity-0'}`}
          />
          <canvas ref={canvasRef} className="hidden" />

          <div
            className={`relative z-10 w-52 h-64 rounded-3xl border-2 transition-all duration-300 flex flex-col items-center justify-center ${
              scanState === 'success'
                ? 'border-emerald-400 bg-emerald-500/15'
                : scanState === 'duplicate'
                ? 'border-blue-400 bg-blue-500/15'
                : scanState === 'spoof'
                ? 'border-amber-400 bg-amber-500/15'
                : scanState === 'fail'
                ? 'border-red-400 bg-red-500/15'
                : 'border-white/80 bg-white/10'
            }`}
          >
            <ScanFace className="w-16 h-16 text-white drop-shadow" />
            <span className="mt-3 px-2.5 py-0.5 rounded-full bg-slate-900/50 text-xs text-white font-medium">Đưa khuôn mặt vào khung</span>
          </div>

          {scanState !== 'idle' && (
            <div className="absolute z-20 inset-x-6 bottom-6">
              {scanState === 'success' && (
                <div className="bg-emerald-600 text-white rounded-xl px-5 py-3.5 shadow-xl flex items-center gap-3">
                  <CheckCircle2 className="w-6 h-6 shrink-0" />
                  <div>
                    <div className="font-semibold text-base">{scanDetail.name} · {scanDetail.time}</div>
                    <div className="text-xs text-emerald-100">{scanDetail.sub}</div>
                  </div>
                </div>
              )}
              {scanState === 'duplicate' && (
                <div className="bg-blue-600 text-white rounded-xl px-5 py-3.5 shadow-xl flex items-center gap-3">
                  <Clock className="w-6 h-6 shrink-0" />
                  <div>
                    <div className="font-semibold text-base">{scanDetail.name} · {scanDetail.time}</div>
                    <div className="text-xs text-blue-100">{scanDetail.sub}</div>
                  </div>
                </div>
              )}
              {scanState === 'spoof' && (
                <div className="bg-amber-600 text-white rounded-xl px-5 py-3.5 shadow-xl flex items-center gap-3">
                  <AlertTriangle className="w-6 h-6 shrink-0" />
                  <div>
                    <div className="font-semibold text-base">Không xác thực được thực thể sống</div>
                    <div className="text-xs text-amber-100">{scanDetail.sub}</div>
                  </div>
                </div>
              )}
              {scanState === 'fail' && (
                <div className="bg-red-600 text-white rounded-xl px-5 py-3.5 shadow-xl flex items-center gap-3">
                  <XCircle className="w-6 h-6 shrink-0" />
                  <div>
                    <div className="font-semibold text-base">Chưa nhận diện được</div>
                    <div className="text-xs text-red-100">{scanDetail.sub}</div>
                  </div>
                </div>
              )}
            </div>
          )}
        </div>

        <div className="mt-6 flex flex-wrap items-center justify-center gap-3">
          <button
            onClick={handleRealCameraScan}
            className="inline-flex items-center gap-2 px-5 py-3 rounded-xl bg-orange-600 hover:bg-orange-700 text-sm font-semibold text-white transition-colors shadow-sm"
          >
            <Camera className="w-4 h-4" />
            Quét khuôn mặt ngay
          </button>
          <button
            onClick={() => {
              setZaloResult(null);
              setShowFaceZalo(true);
            }}
            className="inline-flex items-center gap-2 px-5 py-3 rounded-xl bg-white hover:bg-slate-100 border border-slate-300 text-sm font-medium text-slate-700 transition-colors shadow-2xs"
          >
            <UserPlus className="w-4 h-4 text-orange-600" />
            Đăng ký mặt &amp; Zalo
          </button>
        </div>
      </main>

      <Modal
        open={showFaceZalo}
        onClose={() => {
          setShowFaceZalo(false);
          setZaloResult(null);
          setConsentChecked(false);
          setRegPass('');
        }}
        title="Đăng ký khuôn mặt & Zalo"
        size="md"
      >
        <div className="space-y-4 text-xs text-slate-600">
          <div className="grid grid-cols-2 gap-1 p-1 bg-slate-100 rounded-lg font-medium">
            {[
              { id: 'existing', label: 'Đã có tài khoản' },
              { id: 'new', label: 'Nhân viên mới' },
            ].map((t) => (
              <button
                key={t.id}
                type="button"
                onClick={() => {
                  setRegMode(t.id);
                  setZaloResult(null);
                }}
                className={`py-2 rounded-md transition-colors ${
                  regMode === t.id ? 'bg-white text-slate-900 shadow-2xs' : 'text-slate-600 hover:text-slate-900'
                }`}
              >
                {t.label}
              </button>
            ))}
          </div>

          <div className={regMode === 'new' ? 'grid grid-cols-2 gap-2.5' : 'space-y-2.5'}>
            <input
              value={regCode}
              onChange={(e) => setRegCode(e.target.value)}
              placeholder="Mã nhân viên (VD: NV001)"
              className="w-full px-3 py-2 border border-slate-300 rounded-lg text-slate-900 focus:outline-none focus:border-orange-500"
            />
            {regMode === 'new' && (
              <input
                value={regName}
                onChange={(e) => setRegName(e.target.value)}
                placeholder="Họ và tên"
                className="w-full px-3 py-2 border border-slate-300 rounded-lg text-slate-900 focus:outline-none focus:border-orange-500"
              />
            )}
          </div>

          <input
            type="password"
            value={regPass}
            onChange={(e) => setRegPass(e.target.value)}
            placeholder="Mật khẩu Portal"
            className="w-full px-3 py-2 border border-slate-300 rounded-lg text-slate-900 focus:outline-none focus:border-orange-500"
          />

          <label className="flex items-start gap-2 pt-2 border-t border-slate-100 cursor-pointer text-slate-800 font-medium">
            <input
              type="checkbox"
              checked={consentChecked}
              onChange={(e) => setConsentChecked(e.target.checked)}
              className="mt-0.5 rounded text-orange-600"
            />
            <span>Đồng ý lưu dữ liệu sinh trắc học khuôn mặt (NĐ13)</span>
          </label>

          <div className="flex flex-wrap items-center gap-2 pt-1">
            <button
              disabled={regBusy}
              onClick={() => handleFaceAndZaloRegister({ doFace: true, doZalo: true })}
              className="flex-1 px-3.5 py-2.5 rounded-lg bg-orange-600 text-white font-medium hover:bg-orange-700 disabled:opacity-50"
            >
              {regBusy ? 'Đang xử lý...' : 'Đăng ký mặt & Zalo'}
            </button>
            <button
              disabled={regBusy}
              onClick={() => handleFaceAndZaloRegister({ doFace: true, doZalo: false })}
              className="px-3 py-2.5 rounded-lg border border-slate-300 bg-white text-slate-700 font-medium hover:bg-slate-50 disabled:opacity-50"
            >
              Chỉ ĐK mặt
            </button>
            <button
              disabled={regBusy}
              onClick={() => handleFaceAndZaloRegister({ doFace: false, doZalo: true })}
              className="px-3 py-2.5 rounded-lg border border-slate-300 bg-white text-slate-700 font-medium hover:bg-slate-50 disabled:opacity-50"
            >
              Chỉ lấy mã Zalo
            </button>
          </div>

          {zaloResult && (
            <div className="p-3.5 rounded-xl bg-slate-50 border border-slate-200 flex flex-col items-center gap-2.5 text-center">
              {zaloResult.qr_data_uri && (
                <img src={zaloResult.qr_data_uri} alt="Zalo Link QR" className="w-36 h-36 rounded-lg border border-slate-200 bg-white p-1" />
              )}
              <div className="flex items-center gap-2">
                <code className="px-2.5 py-1 rounded bg-white border border-slate-200 font-mono text-xs font-semibold text-slate-900">
                  {zaloResult.command || `LINK ${zaloResult.token}`}
                </code>
                <button
                  type="button"
                  onClick={() => {
                    navigator.clipboard?.writeText(zaloResult.command || `LINK ${zaloResult.token}`);
                    addToast('Đã sao chép lệnh liên kết Zalo.', 'success');
                  }}
                  className="inline-flex items-center gap-1 px-2.5 py-1 rounded-md border border-slate-300 bg-white text-slate-700 hover:bg-slate-100"
                >
                  <Copy className="w-3 h-3" /> Chép
                </button>
              </div>
              <div className="text-[11px] text-slate-500">
                Gửi lệnh trên tới <strong className="text-slate-700">{zaloResult.bot_name || 'Zalo Bot'}</strong> để hoàn tất liên kết.
              </div>
            </div>
          )}
        </div>
      </Modal>
    </div>
  );
}
