import React, { useState } from 'react';
import {
  ShieldAlert,
  Lock,
  CheckCircle2,
  Clock,
  Search,
  ChevronLeft,
  ChevronRight,
  Download,
  Sliders,
  MonitorSmartphone,
  RefreshCw,
  Check,
  Plus,
  Users,
  Save,
  Edit2,
  Trash2,
  X,
  UserPlus,
  UserMinus,
  UserCheck,
  Settings,
  AlertCircle,
  Info,
  Key,
  Eye,
  EyeOff,
  Sparkles,
  Activity,
  ExternalLink,
} from 'lucide-react';
import { StatusBadge } from './UiPrimitives.jsx';
import { formatDateTimeVn, formatDateVn, formatRolesVi, ROLE_LABELS_VI, RECON_STATUS_VI, apiFetch } from '../api.js';

export function HrDashboardView({
  hrSummary,
  pendingZalo,
  employees,
  strangerAlerts,
  canMutateHr = true,
  canApproveNewEmp = true,
  onGoPayroll,
  onGoApprovals,
  onGoEmployees,
  onChangePeriod,
  onSelectEmployee,
  onApproveNewEmp,
  onReviewZalo,
  onResolveStranger,
  onInspectStranger,
  onToast,
}) {
  const [loadingPeriod, setLoadingPeriod] = useState(false);

  if (!hrSummary) return <div className="text-sm text-slate-500">Đang tải bảng điều khiển HR...</div>;
  const period = hrSummary.period || 'day';
  const anchorStr = hrSummary.date || new Date().toISOString().slice(0, 10);
  const total = Math.max(1, hrSummary.total_active || 1);
  const totalRecs = Math.max(1, period === 'day' ? total : hrSummary.total_records || 1);
  const pctNum = (n, denom = totalRecs) => Math.round((n / Math.max(1, denom)) * 100);
  const pendingEmps = employees.filter((e) => e.status === 'pending_hr');
  const openStrangers = strangerAlerts.filter((a) => !a.resolved_status);
  const compliance = hrSummary.compliance || { bhxh_alerts: [], discipline_alerts: [], doc_alerts: [], stale_biometric_alerts: [] };
  const deptStats = hrSummary.department_stats || [];
  const trend = hrSummary.trend || [];
  const riskTop = hrSummary.attendance_risk_top || [];
  const faceCount = hrSummary.face_registered_count ?? 0;
  const zaloCount = hrSummary.zalo_linked_count ?? 0;
  const periodOt = hrSummary.month_ot_hours ?? 0;
  const pendingOt = hrSummary.pending_ot ?? 0;
  const pendingAdj = hrSummary.pending_adjustments ?? 0;

  const formatIsoLocal = (d) =>
    `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;

  const triggerPeriod = async (nextPeriod, nextRefDate) => {
    if (!onChangePeriod) return;
    setLoadingPeriod(true);
    try {
      await onChangePeriod(nextPeriod, nextRefDate);
    } finally {
      setLoadingPeriod(false);
    }
  };

  const shiftPeriod = (delta) => {
    const [y, m, d] = anchorStr.split('-').map(Number);
    const dt = new Date(y, m - 1, d);
    if (period === 'day') dt.setDate(dt.getDate() + delta);
    else if (period === 'week') dt.setDate(dt.getDate() + delta * 7);
    else if (period === 'month') dt.setMonth(dt.getMonth() + delta);
    else dt.setFullYear(dt.getFullYear() + delta);
    triggerPeriod(period, formatIsoLocal(dt));
  };

  const queueItems = [
    ...pendingEmps.map((e) => ({
      key: `emp-${e.id}`,
      tag: 'NV mới',
      tagStyle: 'pending',
      title: `${e.full_name} (${e.employee_code})`,
      desc: `${e.dept_name || 'Chưa phân phòng'} · Đăng ký qua Kiosk chờ kích hoạt`,
      action: 'Duyệt vào làm',
      canAct: canApproveNewEmp,
      onClick: () => onApproveNewEmp(e),
    })),
    ...pendingZalo.map((z) => ({
      key: `zalo-${z.id}`,
      tag: 'Zalo',
      tagStyle: 'asking',
      title: `${z.employee_name} (${z.employee_code})`,
      desc: `${z.is_change_request ? 'Đổi Zalo' : 'Liên kết Zalo mới'}: ${z.zalo_display_name || z.zalo_user_id}`,
      action: 'Xác nhận',
      onClick: () => onReviewZalo(z.id, true),
    })),
    ...(compliance.bhxh_alerts || []).map((a) => ({
      key: `bhxh-${a.employee_id}`,
      tag: 'BHXH',
      tagStyle: 'missing',
      title: `${a.full_name} (${a.employee_code})`,
      desc: a.message,
      action: 'Xem HS',
      onClick: () => {
        const found = employees.find((e) => e.id === a.employee_id);
        if (found) onSelectEmployee(found);
      },
    })),
    ...(compliance.discipline_alerts || []).map((a) => ({
      key: `disc-${a.employee_id}`,
      tag: 'Kỷ luật',
      tagStyle: 'missing',
      title: `${a.full_name} (${a.employee_code})`,
      desc: (a.reasons || []).join('; '),
      action: 'Đối chiếu',
      onClick: () => {
        const found = employees.find((e) => e.id === a.employee_id);
        if (found) onSelectEmployee(found);
      },
    })),
    ...(compliance.doc_alerts || []).map((a) => ({
      key: `doc-${a.leave_request_id}`,
      tag: 'Chứng từ',
      tagStyle: 'asking',
      title: `${a.full_name} (${a.employee_code})`,
      desc: `${a.request_code} · Trạng thái chứng từ: ${a.doc_status}`,
      action: 'Ghi nhận',
      onClick: () => onToast(`Đã đánh dấu theo dõi chứng từ ${a.request_code}.`, 'info'),
    })),
    ...openStrangers.map((a) => ({
      key: `str-${a.id}`,
      tag: 'Camera lạ',
      tagStyle: 'late',
      title: `Cảnh báo ${a.reason}`,
      desc: `Ghi nhận lúc ${formatDateTimeVn(a.captured_at)}${a.has_snapshot ? ' · Có ảnh khuôn mặt' : ''}`,
      action: 'Xem chi tiết',
      canAct: true,
      onClick: () => (onInspectStranger ? onInspectStranger(a) : onResolveStranger(a.id, 'dismiss')),
    })),
  ];

  const warnCount =
    (compliance.bhxh_alerts?.length || 0) +
    (compliance.discipline_alerts?.length || 0) +
    (compliance.doc_alerts?.length || 0);

  const periodTitleMap = {
    day: 'hôm nay',
    week: 'trong tuần',
    month: 'trong tháng',
    year: 'trong năm',
  };
  const trendTitleMap = {
    day: 'Xu hướng chuyên cần (7 ngày gần nhất)',
    week: 'Xu hướng chuyên cần theo ngày trong tuần',
    month: 'Xu hướng chuyên cần theo tuần trong tháng',
    year: 'Xu hướng chuyên cần 12 tháng trong năm',
  };

  return (
    <div className={`space-y-6 transition-opacity ${loadingPeriod ? 'opacity-60' : ''}`}>
      {/* Header + Bộ lọc Ngày / Tuần / Tháng / Năm */}
      <div className="flex flex-col md:flex-row md:items-center justify-between gap-4">
        <h1 className="text-xl font-semibold text-slate-900">Bảng điều khiển Nhân sự</h1>

        <div className="flex flex-wrap items-center gap-2">
          <div className="inline-flex rounded-lg border border-slate-200 bg-white p-0.5 text-xs shadow-2xs">
            {[
              { id: 'day', label: 'Ngày' },
              { id: 'week', label: 'Tuần' },
              { id: 'month', label: 'Tháng' },
              { id: 'year', label: 'Năm' },
            ].map((p) => (
              <button
                key={p.id}
                type="button"
                disabled={loadingPeriod}
                onClick={() => triggerPeriod(p.id, anchorStr)}
                className={`px-3 py-1.5 rounded-md font-medium transition-colors ${
                  period === p.id ? 'bg-orange-600 text-white shadow-2xs' : 'text-slate-600 hover:text-slate-900 hover:bg-slate-50'
                }`}
              >
                {p.label}
              </button>
            ))}
          </div>

          <div className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-1.5 py-1 text-xs shadow-2xs">
            <button
              type="button"
              disabled={loadingPeriod}
              onClick={() => shiftPeriod(-1)}
              title="Kỳ trước"
              className="p-1 rounded-md text-slate-600 hover:bg-slate-100 disabled:opacity-50"
            >
              <ChevronLeft className="w-3.5 h-3.5" />
            </button>
            <span className="px-2 font-semibold text-slate-800 tabular-nums min-w-[104px] text-center">
              {hrSummary.period_label || formatDateVn(hrSummary.date)}
            </span>
            <button
              type="button"
              disabled={loadingPeriod}
              onClick={() => shiftPeriod(1)}
              title="Kỳ sau"
              className="p-1 rounded-md text-slate-600 hover:bg-slate-100 disabled:opacity-50"
            >
              <ChevronRight className="w-3.5 h-3.5" />
            </button>
          </div>
        </div>
      </div>

      {/* Hàng 1: 4 KPI tổng hợp theo kỳ đang chọn */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
        {[
          {
            label: period === 'day' ? 'Có mặt trong ngày' : `Đi làm ${periodTitleMap[period]}`,
            val: period === 'day' ? `${hrSummary.present_count} / ${hrSummary.total_active}` : `${hrSummary.present_count} lượt`,
            badge: `${pctNum(hrSummary.present_count)}%`,
            accent: 'text-emerald-600',
            onClick: onGoPayroll,
          },
          {
            label: `Nghỉ phép & OT ${period === 'day' ? 'tháng' : periodTitleMap[period]}`,
            val: `${hrSummary.leave_count} nghỉ · ${periodOt}g OT`,
            badge: hrSummary.pending_leaves + pendingOt > 0 ? `${hrSummary.pending_leaves + pendingOt} chờ duyệt` : null,
            accent: 'text-blue-600',
            onClick: () => onGoApprovals && onGoApprovals(hrSummary.pending_leaves > 0 ? 'pending' : pendingOt > 0 ? 'ot' : 'pending'),
          },
          {
            label: `Thiếu lượt ${periodTitleMap[period]}`,
            val: `${hrSummary.missing_count}`,
            badge: hrSummary.pending_explanations > 0 ? `${hrSummary.pending_explanations} giải trình` : pendingAdj > 0 ? `${pendingAdj} điều chỉnh` : null,
            accent: 'text-red-600',
            onClick: () => {
              if (hrSummary.pending_explanations > 0 && onGoApprovals) {
                onGoApprovals('explanations');
              } else if (onGoPayroll) {
                onGoPayroll();
              }
            },
          },
          {
            label: 'Cảnh báo tuân thủ',
            val: `${warnCount}`,
            badge: `${hrSummary.online_kiosks}/${hrSummary.total_kiosks} Kiosk`,
            accent: warnCount > 0 ? 'text-amber-600' : 'text-emerald-600',
            onClick: () => {
              if (warnCount > 0) {
                const el = document.getElementById('hr-action-queue');
                if (el) el.scrollIntoView({ behavior: 'smooth', block: 'start' });
              } else if (onGoEmployees) {
                onGoEmployees();
              }
            },
          },
        ].map((k) => (
          <button
            key={k.label}
            type="button"
            onClick={k.onClick}
            className="text-left bg-white rounded-xl border border-slate-200 p-4 shadow-xs hover:border-orange-300 hover:shadow-sm transition-all cursor-pointer"
          >
            <div className="flex items-center justify-between gap-2">
              <span className="text-xs font-medium text-slate-500">{k.label}</span>
              {k.badge && (
                <span className="px-2 py-0.5 rounded-full bg-slate-100 text-slate-600 text-[11px] font-medium tabular-nums">
                  {k.badge}
                </span>
              )}
            </div>
            <div className={`text-xl font-semibold mt-2 tabular-nums ${k.accent}`}>{k.val}</div>
          </button>
        ))}
      </div>

      {/* Hàng 2: Chuyên cần theo Phòng ban & Biểu đồ xu hướng theo kỳ */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-6">
        <div className="lg:col-span-7 bg-white rounded-xl border border-slate-200 shadow-xs overflow-hidden">
          <div className="px-5 py-4 border-b border-slate-200 flex items-center justify-between">
            <h2 className="text-sm font-semibold text-slate-900">
              Chuyên cần theo Phòng ban · {hrSummary.period_label}
            </h2>
            <button onClick={onGoEmployees} className="text-xs font-medium text-orange-600 hover:text-orange-700">
              Danh sách nhân sự →
            </button>
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-left border-collapse text-xs">
              <thead>
                <tr className="border-b border-slate-200 bg-slate-50/80 text-[11px] font-semibold text-slate-500 uppercase">
                  <th className="py-2.5 px-4">Phòng ban</th>
                  <th className="py-2.5 px-3 text-center">{period === 'day' ? 'Có mặt' : 'Đi làm'}</th>
                  <th className="py-2.5 px-3 w-36">Tỷ lệ</th>
                  <th className="py-2.5 px-2.5 text-center">Muộn</th>
                  <th className="py-2.5 px-2.5 text-center">Nghỉ</th>
                  <th className="py-2.5 px-2.5 text-center">Thiếu</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 tabular-nums">
                {deptStats.length === 0 ? (
                  <tr>
                    <td colSpan={6} className="py-6 text-center text-slate-400">Chưa có dữ liệu phòng ban.</td>
                  </tr>
                ) : (
                  deptStats.map((d) => {
                    const p = d.rate ?? pctNum(d.present, d.total);
                    return (
                      <tr key={d.id} className="hover:bg-slate-50/70">
                        <td className="py-2.5 px-4 font-medium text-slate-900">{d.name}</td>
                        <td className="py-2.5 px-3 text-center font-semibold text-emerald-700">
                          {period === 'day' ? `${d.present}/${d.total}` : `${d.present}/${d.total_shifts || 0}`}
                        </td>
                        <td className="py-2.5 px-3">
                          <div className="flex items-center gap-2">
                            <div className="flex-1 h-2 rounded-full bg-slate-100 overflow-hidden">
                              <div className="h-full bg-emerald-500 rounded-full" style={{ width: `${p}%` }} />
                            </div>
                            <span className="text-[11px] text-slate-500 w-8 text-right">{p}%</span>
                          </div>
                        </td>
                        <td className="py-2.5 px-2.5 text-center text-amber-700 font-medium">{d.late || '—'}</td>
                        <td className="py-2.5 px-2.5 text-center text-blue-700 font-medium">{d.leave || '—'}</td>
                        <td className="py-2.5 px-2.5 text-center text-red-600 font-semibold">{d.missing || '—'}</td>
                      </tr>
                    );
                  })
                )}
              </tbody>
            </table>
          </div>
        </div>

        <div className="lg:col-span-5 bg-white rounded-xl border border-slate-200 p-5 shadow-xs flex flex-col justify-between">
          <div>
            <div className="flex items-center justify-between gap-2 mb-3">
              <h2 className="text-sm font-semibold text-slate-900">{trendTitleMap[period]}</h2>
            </div>
            {trend.length === 0 ? (
              <div className="py-10 text-center text-xs text-slate-400">Chưa có dữ liệu đối chiếu trong kỳ này.</div>
            ) : (
              (() => {
                const maxScale = Math.max(
                  1,
                  ...trend.map((t) => t.on_time + t.late + t.leave + t.missing)
                );
                const hPx = (n) => `${Math.max(n > 0 ? 4 : 0, Math.round((n / maxScale) * 120))}px`;
                return (
                  <div className="h-40 flex items-end justify-between gap-1.5 pt-4">
                    {trend.map((item) => {
                      const sum = item.on_time + item.late + item.leave + item.missing;
                      return (
                        <div
                          key={item.label}
                          title={`${item.tooltip}: ${item.on_time} đúng giờ · ${item.late} muộn · ${item.leave} phép · ${item.missing} thiếu`}
                          className="flex-1 flex flex-col items-center gap-1.5 min-w-0"
                        >
                          <div className="w-full max-w-[26px] flex flex-col-reverse rounded-md overflow-hidden bg-slate-100 min-h-[4px]">
                            {sum > 0 && (
                              <>
                                {item.on_time > 0 && <div className="bg-emerald-500 w-full" style={{ height: hPx(item.on_time) }} />}
                                {item.late > 0 && <div className="bg-amber-500 w-full" style={{ height: hPx(item.late) }} />}
                                {item.leave > 0 && <div className="bg-blue-500 w-full" style={{ height: hPx(item.leave) }} />}
                                {item.missing > 0 && <div className="bg-red-500 w-full" style={{ height: hPx(item.missing) }} />}
                              </>
                            )}
                          </div>
                          <span className="text-[10px] text-slate-500 tabular-nums truncate w-full text-center">{item.label}</span>
                        </div>
                      );
                    })}
                  </div>
                );
              })()
            )}
          </div>
          <div className="pt-3 mt-3 border-t border-slate-100 flex flex-wrap items-center justify-between gap-2 text-[11px] text-slate-500">
            <div className="flex items-center gap-3">
              <span className="inline-flex items-center gap-1"><span className="w-2 h-2 rounded-full bg-emerald-500" />Đúng giờ</span>
              <span className="inline-flex items-center gap-1"><span className="w-2 h-2 rounded-full bg-amber-500" />Muộn</span>
              <span className="inline-flex items-center gap-1"><span className="w-2 h-2 rounded-full bg-blue-500" />Phép</span>
              <span className="inline-flex items-center gap-1"><span className="w-2 h-2 rounded-full bg-red-500" />Thiếu</span>
            </div>
            <button onClick={onGoPayroll} className="text-orange-600 font-medium hover:text-orange-700">Kỳ công →</button>
          </div>
        </div>
      </div>

      {/* Hàng 3: Hàng chờ Cần xử lý & Giám sát rủi ro / Định danh / NĐ13 */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-6">
        <div id="hr-action-queue" className="lg:col-span-7 bg-white rounded-xl border border-slate-200 shadow-xs overflow-hidden scroll-mt-20">
          <div className="px-5 py-4 border-b border-slate-200 flex items-center justify-between">
            <h2 className="text-sm font-semibold text-slate-900">Hàng chờ Cần xử lý</h2>
            <span className="px-2 py-0.5 rounded-full bg-red-50 text-red-700 text-xs font-semibold tabular-nums">{queueItems.length}</span>
          </div>
          <div className="divide-y divide-slate-100 max-h-[380px] overflow-y-auto">
            {queueItems.length === 0 ? (
              <div className="p-6 text-center text-xs text-slate-400">Không có việc tồn đọng cần xử lý.</div>
            ) : (
              queueItems.map((item) => (
                <div key={item.key} className="px-5 py-3.5 flex items-center justify-between gap-4 hover:bg-slate-50/70">
                  <div className="min-w-0">
                    <div className="flex items-center gap-2">
                      <StatusBadge status={item.tagStyle} text={item.tag} />
                      <span className="text-sm font-medium text-slate-900 truncate">{item.title}</span>
                    </div>
                    <p className="text-xs text-slate-500 mt-1">{item.desc}</p>
                  </div>
                  {(item.canAct ?? canMutateHr) && (
                    <button
                      onClick={item.onClick}
                      className="shrink-0 px-3 py-1.5 rounded-lg border border-slate-300 bg-white text-xs font-medium text-slate-700 hover:bg-slate-50"
                    >
                      {item.action}
                    </button>
                  )}
                </div>
              ))
            )}
          </div>
        </div>

        <div className="lg:col-span-5 space-y-5">
          {/* Top nhân sự cần lưu ý chuyên cần */}
          <div className="bg-white rounded-xl border border-slate-200 p-5 shadow-xs space-y-3">
            <div className="flex items-center justify-between">
              <h2 className="text-sm font-semibold text-slate-900">
                Cần lưu ý chuyên cần ({period === 'day' ? '30 ngày qua' : hrSummary.period_label})
              </h2>
              <span className="text-[11px] text-slate-400">Top {riskTop.length}</span>
            </div>
            {riskTop.length === 0 ? (
              <div className="text-xs text-emerald-700 bg-emerald-50 border border-emerald-200 rounded-lg px-3 py-2.5">
                Không có ghi nhận đi muộn hoặc thiếu lượt trong giai đoạn này.
              </div>
            ) : (
              <div className="divide-y divide-slate-100 text-xs">
                {riskTop.map((r) => (
                  <button
                    key={r.employee_id}
                    type="button"
                    onClick={() => {
                      const found = employees.find((e) => e.id === r.employee_id);
                      if (found) onSelectEmployee(found);
                    }}
                    className="w-full text-left py-2.5 flex items-center justify-between gap-3 hover:bg-slate-50/70 rounded-lg px-1.5 transition-colors"
                  >
                    <div className="min-w-0">
                      <div className="font-medium text-slate-900 truncate">{r.full_name} ({r.employee_code})</div>
                      <div className="text-[11px] text-slate-500 truncate">{r.department_name}</div>
                    </div>
                    <div className="text-right shrink-0 tabular-nums">
                      {r.late_days > 0 && <div className="text-amber-700 font-medium">{r.late_days} lần muộn ({r.total_late_minutes}p)</div>}
                      {r.missing_days > 0 && <div className="text-red-600 font-semibold">{r.missing_days} ngày thiếu</div>}
                    </div>
                  </button>
                ))}
              </div>
            )}
          </div>

          {/* Sẵn sàng Định danh số & Tuân thủ NĐ13 72h */}
          <div className="bg-white rounded-xl border border-slate-200 p-5 shadow-xs space-y-4">
            <div className="flex items-center justify-between">
              <h2 className="text-sm font-semibold text-slate-900">Định danh số &amp; Tuân thủ NĐ13</h2>
              <StatusBadge
                status={(compliance.stale_biometric_alerts?.length || 0) === 0 ? 'approved' : 'missing'}
                text={(compliance.stale_biometric_alerts?.length || 0) === 0 ? '72h Sạch 100%' : `${compliance.stale_biometric_alerts.length} cảnh báo`}
              />
            </div>
            <div className="space-y-2.5 text-xs tabular-nums">
              <div>
                <div className="flex justify-between mb-1">
                  <span className="text-slate-600">Đăng ký Khuôn mặt AI</span>
                  <span className="font-semibold text-slate-900">{faceCount}/{hrSummary.total_active} ({pctNum(faceCount, total)}%)</span>
                </div>
                <div className="h-2 rounded-full bg-slate-100 overflow-hidden">
                  <div className="h-full bg-orange-500 rounded-full" style={{ width: `${pctNum(faceCount, total)}%` }} />
                </div>
              </div>
              <div>
                <div className="flex justify-between mb-1">
                  <span className="text-slate-600">Liên kết Zalo Bot</span>
                  <span className="font-semibold text-slate-900">{zaloCount}/{hrSummary.total_active} ({pctNum(zaloCount, total)}%)</span>
                </div>
                <div className="h-2 rounded-full bg-slate-100 overflow-hidden">
                  <div className="h-full bg-blue-500 rounded-full" style={{ width: `${pctNum(zaloCount, total)}%` }} />
                </div>
              </div>
            </div>
            {(compliance.stale_biometric_alerts || []).length > 0 && (
              <div className="space-y-1.5 text-xs pt-2 border-t border-slate-100">
                {compliance.stale_biometric_alerts.map((s) => (
                  <div key={s.employee_code} className="flex items-center gap-2 px-3 py-2 rounded-lg bg-red-50 border border-red-200 text-red-900">
                    <Clock className="w-3.5 h-3.5 text-red-600 shrink-0" />
                    <span>{s.full_name} ({s.employee_code}) · Nghỉ {s.resigned_at} vẫn còn dữ liệu định danh</span>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}

export function HrEmployeesView({
  employees,
  departments,
  canManageHr = true,
  isAdmin = false,
  onSelectEmployee,
  onOpenAddEmp,
  onOpenDeptBal,
  onAssignRole,
  onChangePeriod,
}) {
  const [empSearch, setEmpSearch] = useState('');
  const [empDeptFilter, setEmpDeptFilter] = useState('Tất cả');
  const [empStatusFilter, setEmpStatusFilter] = useState('all');
  const [loadingPeriod, setLoadingPeriod] = useState(false);

  const visibleBase = employees.filter((e) => !e.is_system_account || isAdmin);
  const firstEmp = visibleBase[0] || employees[0];
  const period = firstEmp?.period || 'day';
  const anchorStr = firstEmp?.period_date || new Date().toISOString().slice(0, 10);
  const periodLabel = firstEmp?.period_label || formatDateVn(anchorStr);

  const formatIsoLocal = (d) =>
    `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;

  const triggerPeriod = async (nextPeriod, nextRefDate) => {
    if (!onChangePeriod) return;
    setLoadingPeriod(true);
    try {
      await onChangePeriod(nextPeriod, nextRefDate);
    } finally {
      setLoadingPeriod(false);
    }
  };

  const shiftPeriod = (delta) => {
    const [y, m, d] = anchorStr.split('-').map(Number);
    const dt = new Date(y, m - 1, d);
    if (period === 'day') dt.setDate(dt.getDate() + delta);
    else if (period === 'month') dt.setMonth(dt.getMonth() + delta);
    else dt.setFullYear(dt.getFullYear() + delta);
    triggerPeriod(period, formatIsoLocal(dt));
  };

  const warnCount = visibleBase.filter((e) => (e.missing_count || 0) > 0 || (e.late_count || 0) >= 3 || e.unpaid_month >= 12 || e.absent_30d >= 3).length;
  const leaveCount = visibleBase.filter((e) => (e.leave_days || 0) > 0 || (e.business_trip_days || 0) > 0 || e.today_time === 'Nghỉ phép' || e.today_time === 'Công tác').length;

  const filteredEmps = visibleBase.filter((e) => {
    const q = empSearch.trim().toLowerCase();
    const matchSearch = !q || e.full_name.toLowerCase().includes(q) || e.employee_code.toLowerCase().includes(q);
    const matchDept = empDeptFilter === 'Tất cả' || e.dept_name === empDeptFilter;
    const matchStatus =
      empStatusFilter === 'all' ||
      (empStatusFilter === 'warning' && ((e.missing_count || 0) > 0 || (e.late_count || 0) >= 3 || e.unpaid_month >= 12 || e.absent_30d >= 3)) ||
      (empStatusFilter === 'leave' && ((e.leave_days || 0) > 0 || (e.business_trip_days || 0) > 0 || e.today_time === 'Nghỉ phép' || e.today_time === 'Công tác'));
    return matchSearch && matchDept && matchStatus;
  });

  return (
    <div className={`space-y-5 transition-opacity ${loadingPeriod ? 'opacity-60' : ''}`}>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-xl font-semibold text-slate-900">Nhân viên</h1>

        <div className="flex flex-wrap items-center gap-2">
          <div className="inline-flex rounded-lg border border-slate-200 bg-white p-0.5 text-xs shadow-2xs">
            {[
              { id: 'day', label: 'Ngày' },
              { id: 'month', label: 'Tháng' },
              { id: 'year', label: 'Năm' },
            ].map((p) => (
              <button
                key={p.id}
                type="button"
                disabled={loadingPeriod}
                onClick={() => triggerPeriod(p.id, anchorStr)}
                className={`px-3 py-1.5 rounded-md font-medium transition-colors ${
                  period === p.id ? 'bg-orange-600 text-white shadow-2xs' : 'text-slate-600 hover:text-slate-900 hover:bg-slate-50'
                }`}
              >
                {p.label}
              </button>
            ))}
          </div>

          <div className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-1.5 py-1 text-xs shadow-2xs">
            <button
              type="button"
              disabled={loadingPeriod}
              onClick={() => shiftPeriod(-1)}
              title="Kỳ trước"
              className="p-1 rounded-md text-slate-600 hover:bg-slate-100 disabled:opacity-50"
            >
              <ChevronLeft className="w-3.5 h-3.5" />
            </button>
            <span className="px-2 font-semibold text-slate-800 tabular-nums min-w-[96px] text-center">
              {periodLabel}
            </span>
            <button
              type="button"
              disabled={loadingPeriod}
              onClick={() => shiftPeriod(1)}
              title="Kỳ sau"
              className="p-1 rounded-md text-slate-600 hover:bg-slate-100 disabled:opacity-50"
            >
              <ChevronRight className="w-3.5 h-3.5" />
            </button>
          </div>

          {canManageHr && (
            <>
              <button
                onClick={onOpenDeptBal}
                className="px-3.5 py-2 rounded-lg border border-slate-300 bg-white text-xs font-medium text-slate-700 hover:bg-slate-50"
              >
                Phòng ban &amp; Quỹ phép
              </button>
              <button
                onClick={onOpenAddEmp}
                className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg bg-orange-600 text-xs font-medium text-white hover:bg-orange-700"
              >
                <Plus className="w-3.5 h-3.5" />
                Thêm nhân viên
              </button>
            </>
          )}
        </div>
      </div>

      <div className="bg-white rounded-xl border border-slate-200 p-3.5 flex flex-wrap items-center gap-3 shadow-xs">
        <div className="relative flex-1 min-w-[220px]">
          <Search className="w-4 h-4 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2" />
          <input
            value={empSearch}
            onChange={(e) => setEmpSearch(e.target.value)}
            placeholder="Tìm tên, mã NV..."
            className="w-full pl-9 pr-3 py-1.5 text-sm border border-slate-200 rounded-lg focus:outline-none focus:border-orange-500"
          />
        </div>
        <select
          value={empDeptFilter}
          onChange={(e) => setEmpDeptFilter(e.target.value)}
          className="px-3 py-1.5 text-sm border border-slate-200 rounded-lg bg-white text-slate-700"
        >
          <option value="Tất cả">Tất cả phòng ban</option>
          {departments.map((d) => (
            <option key={d.id} value={d.name}>{d.name}</option>
          ))}
        </select>
        <div className="flex items-center gap-1 p-1 bg-slate-100 rounded-lg text-xs">
          {[
            { id: 'all', label: `Tất cả (${visibleBase.length})` },
            { id: 'leave', label: `Nghỉ / Công tác (${leaveCount})` },
            { id: 'warning', label: `Cảnh báo (${warnCount})` },
          ].map((f) => (
            <button
              key={f.id}
              onClick={() => setEmpStatusFilter(f.id)}
              className={`px-2.5 py-1 rounded-md font-medium transition-colors ${
                empStatusFilter === f.id ? 'bg-white text-slate-900 shadow-xs' : 'text-slate-600 hover:text-slate-900'
              }`}
            >
              {f.label}
            </button>
          ))}
        </div>
      </div>

      <div className="bg-white rounded-xl border border-slate-200 shadow-xs overflow-hidden">
        <div className="overflow-x-auto">
          <table className="w-full text-left border-collapse">
            <thead>
              <tr className="border-b border-slate-200 bg-slate-50/80 text-xs font-semibold text-slate-500 uppercase tracking-wider">
                <th className="py-3 px-4">Nhân viên</th>
                <th className="py-3 px-4">Vai trò</th>
                <th className="py-3 px-4">Tình trạng</th>
                <th className="py-3 px-4">Số giờ làm</th>
                <th className="py-3 px-4">Nghỉ / Công tác</th>
                <th className="py-3 px-4">Muộn / Thiếu</th>
                <th className="py-3 px-4">Phép năm</th>
                <th className="py-3 px-4 text-right"></th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100 text-sm">
              {filteredEmps.map((emp) => (
                <tr
                  key={emp.id}
                  onClick={() => onSelectEmployee(emp)}
                  className="hover:bg-slate-50/80 cursor-pointer transition-colors"
                >
                  <td className="py-3.5 px-4">
                    <div className="font-medium text-slate-900 flex items-center gap-2">
                      {emp.full_name}
                      {emp.status === 'pending_hr' && <StatusBadge status="pending" text="Chờ duyệt" />}
                      {emp.status === 'resigned' && <StatusBadge status="rejected" text="Đã nghỉ việc" />}
                    </div>
                    <div className="text-xs text-slate-500">{emp.employee_code} · {emp.dept_name}</div>
                  </td>
                  <td className="py-3.5 px-4 text-xs" onClick={(e) => e.stopPropagation()}>
                    {isAdmin ? (
                      <select
                        value={emp.role}
                        onChange={(e) => onAssignRole(emp.id, e.target.value)}
                        className="px-2 py-1 border border-slate-200 rounded-md bg-white text-xs"
                      >
                        {['employee', 'manager', 'hr', 'director', 'admin'].map((r) => (
                          <option key={r} value={r}>{ROLE_LABELS_VI[r]}</option>
                        ))}
                      </select>
                    ) : (
                      <span className="text-slate-700">{formatRolesVi(emp) || ROLE_LABELS_VI[emp.role] || emp.role}</span>
                    )}
                  </td>
                  <td className="py-3.5 px-4">
                    <StatusBadge status={emp.today_status} text={emp.today_time} />
                  </td>
                  <td className="py-3.5 px-4 text-xs tabular-nums">
                    <div className="font-semibold text-slate-900">
                      {emp.worked_hours > 0 ? `${emp.worked_hours}g` : '—'}
                      {period !== 'day' && emp.worked_units > 0 ? (
                        <span className="font-normal text-slate-500 ml-1">({emp.worked_units} công)</span>
                      ) : null}
                    </div>
                    {emp.period_ot_hours > 0 && (
                      <div className="text-[11px] text-orange-600 font-medium">+{emp.period_ot_hours}g OT</div>
                    )}
                  </td>
                  <td className="py-3.5 px-4 text-xs tabular-nums text-slate-600">
                    {(emp.leave_days || 0) === 0 && (emp.business_trip_days || 0) === 0 ? (
                      '—'
                    ) : (
                      <div className="space-y-0.5">
                        {emp.leave_days > 0 && <div className="text-blue-700 font-medium">{emp.leave_days} ngày nghỉ</div>}
                        {emp.business_trip_days > 0 && <div className="text-purple-700 font-medium">{emp.business_trip_days} ngày công tác</div>}
                      </div>
                    )}
                  </td>
                  <td className="py-3.5 px-4 text-xs tabular-nums">
                    {(emp.late_count || 0) === 0 && (emp.missing_count || 0) === 0 ? (
                      <span className="text-slate-400">—</span>
                    ) : (
                      <div className="space-y-0.5">
                        {emp.late_count > 0 && <div className="text-amber-700 font-medium">{emp.late_count} muộn</div>}
                        {emp.missing_count > 0 && <div className="text-red-600 font-semibold">{emp.missing_count} thiếu</div>}
                      </div>
                    )}
                  </td>
                  <td className="py-3.5 px-4 text-xs tabular-nums text-slate-700">
                    <strong className="text-slate-900">{Number(emp.annual_left || 0).toFixed(1)}</strong> / {emp.annual_total}
                  </td>
                  <td className="py-3.5 px-4 text-right">
                    <span className="text-xs font-medium text-orange-600 inline-flex items-center gap-1">
                      Chi tiết <ChevronRight className="w-3.5 h-3.5" />
                    </span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}

export function HrPayrollView({
  periods,
  adjustments,
  hrSummary,
  periodSummary,
  selectedPeriodCode,
  canMutateHr = true,
  onSelectPeriodCode,
  onReconcileDate,
  onLockPeriod,
  onCreatePeriod,
  onDownloadCsv,
  onGoApprovals,
}) {
  const [payrollTab, setPayrollTab] = useState('summary');
  const [empFilter, setEmpFilter] = useState('');
  const [onlyRisk, setOnlyRisk] = useState(false);
  const [reconcileDate, setReconcileDate] = useState(new Date().toISOString().slice(0, 10));
  const [showNewPeriod, setShowNewPeriod] = useState(false);
  const [ppCode, setPpCode] = useState('');
  const [ppStart, setPpStart] = useState('');
  const [ppEnd, setPpEnd] = useState('');

  const curPeriod = periods.find((p) => p.period_code === selectedPeriodCode) || periods[0];
  const pInfo = periodSummary?.period || curPeriod;
  const isLocked = pInfo?.status === 'locked';
  const totals = periodSummary?.totals || {};
  const empRows = periodSummary?.employees || [];
  const detailRows = periodSummary?.detail_rows || [];
  const periodsHistory = periodSummary?.periods_history || [];
  const auditHistory = periodSummary?.audit_history || [];

  const filteredEmpRows = empRows.filter((r) => {
    const q = empFilter.trim().toLowerCase();
    const matchQ = !q || r.full_name.toLowerCase().includes(q) || r.employee_code.toLowerCase().includes(q) || (r.dept_name || '').toLowerCase().includes(q);
    const matchRisk = !onlyRisk || !r.is_clean || r.late_count > 0;
    return matchQ && matchRisk;
  });

  const PAYROLL_ACTION_VI = {
    payroll_period_locked: 'Khóa sổ kỳ công',
    payroll_period_created: 'Tạo kỳ công mới',
    period_csv_exported: 'Xuất bảng công CSV',
    reconcile_date: 'Đối chiếu chấm công ngày',
    manual_attendance_created: 'Chấm công tay bổ sung',
    period_adjustment_created: 'Tạo bút toán điều chỉnh',
  };

  return (
    <div className="space-y-5">
      {/* Header Kỳ công */}
      <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2.5">
          <h1 className="text-xl font-semibold text-slate-900">
            Kỳ công {curPeriod ? curPeriod.period_code : ''}
          </h1>
          <StatusBadge status={isLocked ? 'approved' : 'late'} text={isLocked ? 'Đã khóa sổ' : 'Đang mở'} />
          {pInfo?.start_date && pInfo?.end_date && (
            <span className="text-xs text-slate-500 tabular-nums">
              {formatDateVn(pInfo.start_date)} – {formatDateVn(pInfo.end_date)}
            </span>
          )}
          {isLocked && pInfo?.locked_by_name && (
            <span className="text-xs text-slate-500">
              Khóa bởi <strong className="text-slate-700">{pInfo.locked_by_name}</strong>
              {pInfo.locked_at ? ` · ${formatDateTimeVn(pInfo.locked_at)}` : ''}
            </span>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <select
            value={selectedPeriodCode}
            onChange={(e) => onSelectPeriodCode(e.target.value)}
            className="px-3 py-1.5 text-xs border border-slate-300 rounded-lg bg-white font-medium text-slate-800"
          >
            {periods.map((p) => (
              <option key={p.id} value={p.period_code}>
                {p.period_code} ({p.status === 'locked' ? 'Đã khóa' : 'Đang mở'})
              </option>
            ))}
          </select>
          {canMutateHr && (
            <button
              onClick={() => setShowNewPeriod(!showNewPeriod)}
              className="px-3 py-1.5 text-xs font-medium rounded-lg border border-slate-300 bg-white hover:bg-slate-50"
            >
              + Kỳ mới
            </button>
          )}
          {canMutateHr && !isLocked && curPeriod && (
            <button
              onClick={() => onLockPeriod(curPeriod.id, curPeriod.period_code)}
              className="px-3.5 py-1.5 rounded-lg bg-orange-600 text-white text-xs font-medium hover:bg-orange-700 inline-flex items-center gap-1.5 shadow-2xs"
            >
              <Lock className="w-3.5 h-3.5" />
              Chốt kỳ {curPeriod.period_code}
            </button>
          )}
          {curPeriod && (
            <button
              onClick={() => onDownloadCsv(curPeriod.period_code, 'summary')}
              className="px-3.5 py-1.5 rounded-lg bg-emerald-600 text-white text-xs font-medium hover:bg-emerald-700 inline-flex items-center gap-1.5 shadow-2xs"
            >
              <Download className="w-3.5 h-3.5" />
              Xuất bảng tổng hợp
            </button>
          )}
          {curPeriod && (
            <button
              onClick={() => onDownloadCsv(curPeriod.period_code, 'detail')}
              className="px-3 py-1.5 rounded-lg border border-emerald-200 bg-emerald-50 text-emerald-700 text-xs font-medium hover:bg-emerald-100 inline-flex items-center gap-1.5"
            >
              <Download className="w-3.5 h-3.5" />
              Xuất chi tiết ngày
            </button>
          )}
        </div>
      </div>

      {showNewPeriod && (
        <div className="bg-white rounded-xl border border-orange-200 p-4 flex flex-wrap items-end gap-3 text-xs">
          <div>
            <label className="block font-medium text-slate-700 mb-1">Mã kỳ (VD: 2027-01)</label>
            <input value={ppCode} onChange={(e) => setPpCode(e.target.value)} className="px-3 py-1.5 border border-slate-300 rounded-lg" />
          </div>
          <div>
            <label className="block font-medium text-slate-700 mb-1">Từ ngày</label>
            <input type="date" value={ppStart} onChange={(e) => setPpStart(e.target.value)} className="px-3 py-1.5 border border-slate-300 rounded-lg" />
          </div>
          <div>
            <label className="block font-medium text-slate-700 mb-1">Đến ngày</label>
            <input type="date" value={ppEnd} onChange={(e) => setPpEnd(e.target.value)} className="px-3 py-1.5 border border-slate-300 rounded-lg" />
          </div>
          <button
            onClick={() => {
              if (!ppCode.trim() || !ppStart || !ppEnd) return;
              onCreatePeriod({ period_code: ppCode.trim(), start_date: ppStart, end_date: ppEnd });
              setPpCode('');
              setShowNewPeriod(false);
            }}
            className="px-4 py-2 rounded-lg bg-orange-600 text-white font-medium hover:bg-orange-700"
          >
            Lưu kỳ công
          </button>
        </div>
      )}

      {/* 4 KPI tổng hợp kỳ công */}
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
        <div className="bg-white rounded-xl border border-slate-200 p-4 shadow-xs">
          <div className="flex items-center justify-between text-xs text-slate-500">
            <span>Tổng công tính lương</span>
            {pInfo?.standard_days ? (
              <span className="px-2 py-0.5 rounded-full bg-slate-100 text-slate-600 text-[11px] font-medium tabular-nums">
                Chuẩn {pInfo.standard_days} ngày
              </span>
            ) : null}
          </div>
          <div className="text-xl font-semibold text-emerald-600 mt-1.5 tabular-nums">
            {totals.total_payable_units ?? 0} công
          </div>
        </div>

        <div className="bg-white rounded-xl border border-slate-200 p-4 shadow-xs">
          <div className="flex items-center justify-between text-xs text-slate-500">
            <span>Tổng giờ làm &amp; OT</span>
            {(totals.total_ot_hours || 0) > 0 && (
              <span className="px-2 py-0.5 rounded-full bg-orange-50 text-orange-700 text-[11px] font-medium tabular-nums">
                +{totals.total_ot_hours}g OT
              </span>
            )}
          </div>
          <div className="text-xl font-semibold text-slate-900 mt-1.5 tabular-nums">
            {totals.total_worked_hours ?? 0}g
          </div>
        </div>

        <div className="bg-white rounded-xl border border-slate-200 p-4 shadow-xs">
          <div className="flex items-center justify-between text-xs text-slate-500">
            <span>Đối soát nhân sự</span>
            {(totals.total_absent_days || 0) > 0 && (
              <span className="px-2 py-0.5 rounded-full bg-red-50 text-red-700 text-[11px] font-medium tabular-nums">
                {totals.total_absent_days} buổi thiếu
              </span>
            )}
          </div>
          <div className="text-xl font-semibold text-blue-600 mt-1.5 tabular-nums">
            {totals.clean_employees ?? 0} / {totals.total_employees ?? 0} đạt
          </div>
        </div>

        <button
          type="button"
          onClick={() => onGoApprovals && onGoApprovals()}
          className="text-left bg-white rounded-xl border border-slate-200 p-4 shadow-xs hover:border-orange-300 transition-colors"
        >
          <div className="flex items-center justify-between text-xs text-slate-500">
            <span>Tồn đọng chờ duyệt</span>
            {(totals.total_adjustments || 0) > 0 && (
              <span className="px-2 py-0.5 rounded-full bg-amber-50 text-amber-700 text-[11px] font-medium tabular-nums">
                {totals.total_adjustments} điều chỉnh
              </span>
            )}
          </div>
          <div className={`text-xl font-semibold mt-1.5 tabular-nums ${(hrSummary?.pending_leaves || 0) + (hrSummary?.pending_explanations || 0) > 0 ? 'text-amber-600' : 'text-emerald-600'}`}>
            {(hrSummary?.pending_leaves || 0) + (hrSummary?.pending_explanations || 0)} đơn
          </div>
        </button>
      </div>

      {/* Tabs nghiệp vụ Kỳ công */}
      <div className="border-b border-slate-200 flex items-center gap-6 text-sm overflow-x-auto">
        {[
          { id: 'summary', label: `Bảng tổng hợp công (${empRows.length})` },
          { id: 'detail', label: `Chi tiết đối soát (${detailRows.length})` },
          { id: 'history', label: `Lịch sử chốt & Xuất (${periodsHistory.length})` },
        ].map((t) => (
          <button
            key={t.id}
            onClick={() => setPayrollTab(t.id)}
            className={`pb-3 font-medium border-b-2 whitespace-nowrap transition-colors ${
              payrollTab === t.id ? 'border-orange-600 text-orange-600' : 'border-transparent text-slate-500 hover:text-slate-800'
            }`}
          >
            {t.label}
          </button>
        ))}
      </div>

      {/* TAB 1: BẢNG TỔNG HỢP CÔNG TOÀN CÔNG TY */}
      {payrollTab === 'summary' && (
        <div className="bg-white rounded-xl border border-slate-200 shadow-xs overflow-hidden">
          <div className="px-4 py-3 border-b border-slate-200 flex flex-wrap items-center justify-between gap-2 bg-slate-50/50">
            <div className="relative flex-1 min-w-[200px] max-w-xs">
              <Search className="w-3.5 h-3.5 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2" />
              <input
                value={empFilter}
                onChange={(e) => setEmpFilter(e.target.value)}
                placeholder="Tìm mã NV, họ tên, phòng ban..."
                className="w-full pl-8 pr-3 py-1.5 text-xs border border-slate-200 rounded-lg bg-white"
              />
            </div>
            <label className="inline-flex items-center gap-2 text-xs text-slate-600 cursor-pointer">
              <input
                type="checkbox"
                checked={onlyRisk}
                onChange={(e) => setOnlyRisk(e.target.checked)}
                className="accent-orange-600"
              />
              <span>Chỉ hiện nhân sự có muộn / thiếu</span>
            </label>
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-left border-collapse text-xs">
              <thead>
                <tr className="border-b border-slate-200 bg-slate-50 text-[11px] font-semibold text-slate-500 uppercase">
                  <th className="py-2.5 px-4">Nhân viên</th>
                  <th className="py-2.5 px-3">Phòng ban</th>
                  <th className="py-2.5 px-2.5 text-center">Đi làm</th>
                  <th className="py-2.5 px-2.5 text-center">Phép / Lễ</th>
                  <th className="py-2.5 px-2.5 text-center">Thiếu</th>
                  <th className="py-2.5 px-2.5 text-center">Điều chỉnh</th>
                  <th className="py-2.5 px-3 text-center">Tổng công</th>
                  <th className="py-2.5 px-3 text-center">Giờ làm / OT</th>
                  <th className="py-2.5 px-2.5 text-center">Muộn</th>
                  <th className="py-2.5 px-3 text-right">Đối soát</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 tabular-nums">
                {filteredEmpRows.map((r) => (
                  <tr key={r.employee_id} className="hover:bg-slate-50/70">
                    <td className="py-2.5 px-4">
                      <div className="font-medium text-slate-900">{r.full_name}</div>
                      <div className="text-[11px] text-slate-400">{r.employee_code}</div>
                    </td>
                    <td className="py-2.5 px-3 text-slate-600">{r.dept_name}</td>
                    <td className="py-2.5 px-2.5 text-center font-medium text-slate-800">{r.worked_days}</td>
                    <td className="py-2.5 px-2.5 text-center text-blue-700">
                      {r.paid_leave_days + r.holiday_days > 0 ? `${r.paid_leave_days + r.holiday_days}` : '—'}
                    </td>
                    <td className="py-2.5 px-2.5 text-center font-semibold text-red-600">
                      {r.absent_days > 0 ? r.absent_days : '—'}
                    </td>
                    <td className="py-2.5 px-2.5 text-center">
                      {r.adjustment_units !== 0 ? (
                        <span className={r.adjustment_units > 0 ? 'text-emerald-600 font-semibold' : 'text-red-600 font-semibold'}>
                          {r.adjustment_units > 0 ? `+${r.adjustment_units}` : r.adjustment_units}
                        </span>
                      ) : '—'}
                    </td>
                    <td className="py-2.5 px-3 text-center font-bold text-emerald-700">{r.payable_units}</td>
                    <td className="py-2.5 px-3 text-center">
                      <span className="font-medium text-slate-800">{r.worked_hours}g</span>
                      {r.ot_hours > 0 && <span className="text-orange-600 font-semibold ml-1">+{r.ot_hours}g</span>}
                    </td>
                    <td className="py-2.5 px-2.5 text-center text-amber-700">
                      {r.late_count > 0 ? `${r.late_count} (${r.late_minutes}p)` : '—'}
                    </td>
                    <td className="py-2.5 px-3 text-right">
                      <StatusBadge status={r.is_clean ? 'approved' : 'missing'} text={r.is_clean ? 'Đạt' : 'Cần đối soát'} />
                    </td>
                  </tr>
                ))}
                {filteredEmpRows.length === 0 && (
                  <tr>
                    <td colSpan={10} className="py-8 text-center text-slate-400">Chưa có dữ liệu công trong kỳ {curPeriod?.period_code}.</td>
                  </tr>
                )}
                {filteredEmpRows.length > 0 && (
                  <tr className="bg-slate-50 font-semibold text-slate-900 border-t-2 border-slate-200">
                    <td className="py-3 px-4" colSpan={2}>TỔNG CỘNG ({filteredEmpRows.length} nhân sự)</td>
                    <td className="py-3 px-2.5 text-center">{filteredEmpRows.reduce((s, r) => s + r.worked_days, 0).toFixed(1)}</td>
                    <td className="py-3 px-2.5 text-center text-blue-700">{filteredEmpRows.reduce((s, r) => s + r.paid_leave_days + r.holiday_days, 0).toFixed(1)}</td>
                    <td className="py-3 px-2.5 text-center text-red-600">{filteredEmpRows.reduce((s, r) => s + r.absent_days, 0)}</td>
                    <td className="py-3 px-2.5 text-center">{filteredEmpRows.reduce((s, r) => s + r.adjustment_units, 0).toFixed(1)}</td>
                    <td className="py-3 px-3 text-center text-emerald-700">{filteredEmpRows.reduce((s, r) => s + r.payable_units, 0).toFixed(1)}</td>
                    <td className="py-3 px-3 text-center">
                      {filteredEmpRows.reduce((s, r) => s + r.worked_hours, 0).toFixed(1)}g
                      {filteredEmpRows.reduce((s, r) => s + r.ot_hours, 0) > 0 && (
                        <span className="text-orange-600 ml-1">+{filteredEmpRows.reduce((s, r) => s + r.ot_hours, 0).toFixed(1)}g</span>
                      )}
                    </td>
                    <td className="py-3 px-2.5 text-center text-amber-700">{filteredEmpRows.reduce((s, r) => s + r.late_count, 0)}</td>
                    <td className="py-3 px-3 text-right"></td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* TAB 2: CHI TIẾT ĐỐI SOÁT NGÀY & BÚT TOÁN ĐIỀU CHỈNH */}
      {payrollTab === 'detail' && (
        <div className="space-y-5">
          {canMutateHr && (
            <div className="bg-white rounded-xl border border-slate-200 p-4 flex flex-wrap items-center justify-between gap-3 shadow-xs">
              <div className="text-xs font-semibold text-slate-800">Chạy đối chiếu chấm công theo ngày</div>
              <div className="flex items-center gap-2">
                <input
                  type="date"
                  value={reconcileDate}
                  onChange={(e) => setReconcileDate(e.target.value)}
                  className="px-2.5 py-1.5 border border-slate-300 rounded-lg text-xs"
                />
                <button
                  onClick={() => onReconcileDate(reconcileDate)}
                  className="px-3.5 py-1.5 rounded-lg bg-slate-900 text-white text-xs font-medium hover:bg-slate-800"
                >
                  Đối chiếu ngày này
                </button>
              </div>
            </div>
          )}

          <div className="bg-white rounded-xl border border-slate-200 shadow-xs overflow-hidden">
            <div className="px-5 py-3.5 border-b border-slate-200 font-semibold text-sm text-slate-900">
              Chi tiết chấm công kỳ {curPeriod?.period_code} ({detailRows.length} bản ghi)
            </div>
            <div className="overflow-x-auto max-h-96">
              <table className="w-full text-left border-collapse text-xs">
                <thead className="sticky top-0 bg-slate-50 z-10">
                  <tr className="border-b border-slate-200 text-slate-500 uppercase">
                    <th className="py-2.5 px-4">Nhân viên</th>
                    <th className="py-2.5 px-3">Ngày</th>
                    <th className="py-2.5 px-3">Vào / Ra</th>
                    <th className="py-2.5 px-3">Trạng thái</th>
                    <th className="py-2.5 px-3">Công / Giờ</th>
                    <th className="py-2.5 px-3">Muộn / Sớm</th>
                    <th className="py-2.5 px-4">Giải thích</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100 tabular-nums">
                  {detailRows.map((r) => (
                    <tr key={r.id} className="hover:bg-slate-50/70">
                      <td className="py-2.5 px-4 font-medium text-slate-900">{r.employee_code} — {r.full_name}</td>
                      <td className="py-2.5 px-3">{formatDateVn(r.work_date)}</td>
                      <td className="py-2.5 px-3 text-slate-600">{r.first_in} – {r.last_out}</td>
                      <td className="py-2.5 px-3"><StatusBadge status={r.status} text={RECON_STATUS_VI[r.status] || r.status} /></td>
                      <td className="py-2.5 px-3 font-semibold">{r.worked_units} ({r.worked_hours}g)</td>
                      <td className="py-2.5 px-3">{r.late_minutes}p / {r.early_leave_minutes}p</td>
                      <td className="py-2.5 px-4 text-slate-600">{r.explanation_text || '—'}</td>
                    </tr>
                  ))}
                  {detailRows.length === 0 && (
                    <tr>
                      <td colSpan={7} className="py-8 text-center text-slate-400">Chưa có bản ghi đối chiếu nào trong kỳ này.</td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
          </div>

          <div className="bg-white rounded-xl border border-slate-200 p-5 shadow-xs space-y-3">
            <h2 className="text-sm font-semibold text-slate-900">Bút toán Điều chỉnh sau Chốt kỳ ({adjustments.length})</h2>
            <div className="space-y-2 text-xs max-h-60 overflow-y-auto">
              {adjustments.length === 0 ? (
                <p className="text-slate-400">Chưa có bút toán điều chỉnh nào.</p>
              ) : (
                adjustments.map((adj) => {
                  const pos = Number(adj.delta_work_units) >= 0;
                  return (
                    <div key={adj.id} className="p-3 rounded-lg border border-slate-200 flex items-center justify-between gap-3">
                      <div>
                        <div className="font-semibold text-slate-900">{adj.employee_label}</div>
                        <div className="text-slate-500 mt-0.5">{adj.reason}</div>
                      </div>
                      <div className="text-right shrink-0">
                        <div className={`font-semibold tabular-nums ${pos ? 'text-emerald-600' : 'text-red-600'}`}>
                          {pos ? `+${adj.delta_work_units}` : adj.delta_work_units} công
                        </div>
                        <div className="text-[11px] text-slate-500 mt-0.5">{adj.source_period} → {adj.target_period}</div>
                      </div>
                    </div>
                  );
                })
              )}
            </div>
          </div>
        </div>
      )}

      {/* TAB 3: LỊCH SỬ CHỐT KỲ CÔNG & NHẬT KÝ ĐỐI SOÁT */}
      {payrollTab === 'history' && (
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-6">
          <div className="lg:col-span-7 bg-white rounded-xl border border-slate-200 shadow-xs overflow-hidden">
            <div className="px-5 py-3.5 border-b border-slate-200 font-semibold text-sm text-slate-900">
              Lịch sử các Kỳ công ({periodsHistory.length})
            </div>
            <div className="overflow-x-auto">
              <table className="w-full text-left border-collapse text-xs">
                <thead>
                  <tr className="border-b border-slate-200 bg-slate-50 text-[11px] font-semibold text-slate-500 uppercase">
                    <th className="py-2.5 px-4">Kỳ công</th>
                    <th className="py-2.5 px-3">Trạng thái</th>
                    <th className="py-2.5 px-3 text-center">Tổng công / OT</th>
                    <th className="py-2.5 px-3">Người chốt &amp; Thời điểm</th>
                    <th className="py-2.5 px-3 text-right">Thao tác</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100 tabular-nums">
                  {periodsHistory.map((p) => (
                    <tr key={p.id} className={`hover:bg-slate-50/70 ${p.period_code === selectedPeriodCode ? 'bg-orange-50/40' : ''}`}>
                      <td className="py-3 px-4">
                        <div className="font-semibold text-slate-900">{p.period_code}</div>
                        <div className="text-[11px] text-slate-400">{formatDateVn(p.start_date)} – {formatDateVn(p.end_date)}</div>
                      </td>
                      <td className="py-3 px-3">
                        <StatusBadge status={p.status === 'locked' ? 'approved' : 'late'} text={p.status === 'locked' ? 'Đã khóa sổ' : 'Đang mở'} />
                      </td>
                      <td className="py-3 px-3 text-center">
                        <div className="font-semibold text-emerald-700">{p.total_units} công</div>
                        {p.total_ot_hours > 0 && <div className="text-[11px] text-orange-600">+{p.total_ot_hours}g OT</div>}
                      </td>
                      <td className="py-3 px-3 text-slate-600">
                        {p.locked_by_name ? (
                          <div>
                            <div className="font-medium text-slate-800">{p.locked_by_name}</div>
                            <div className="text-[11px] text-slate-400">{formatDateTimeVn(p.locked_at)}</div>
                          </div>
                        ) : '—'}
                      </td>
                      <td className="py-3 px-3 text-right">
                        <div className="inline-flex items-center gap-1.5">
                          <button
                            onClick={() => {
                              onSelectPeriodCode(p.period_code);
                              setPayrollTab('summary');
                            }}
                            className="px-2.5 py-1 rounded-md border border-slate-300 bg-white text-slate-700 hover:bg-slate-50 font-medium"
                          >
                            Xem
                          </button>
                          <button
                            onClick={() => onDownloadCsv(p.period_code, 'summary')}
                            className="px-2.5 py-1 rounded-md border border-emerald-200 bg-emerald-50 text-emerald-700 hover:bg-emerald-100 font-medium"
                          >
                            CSV
                          </button>
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>

          <div className="lg:col-span-5 bg-white rounded-xl border border-slate-200 shadow-xs overflow-hidden">
            <div className="px-5 py-3.5 border-b border-slate-200 font-semibold text-sm text-slate-900">
              Nhật ký thao tác Chốt &amp; Đối soát
            </div>
            <div className="divide-y divide-slate-100 text-xs max-h-96 overflow-y-auto">
              {auditHistory.length === 0 ? (
                <div className="p-6 text-center text-slate-400">Chưa có lịch sử thao tác kỳ công.</div>
              ) : (
                auditHistory.map((log) => (
                  <div key={log.id} className="px-4 py-3 space-y-0.5">
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-semibold text-slate-900">{PAYROLL_ACTION_VI[log.action] || log.action}</span>
                      <span className="text-[11px] text-slate-400 tabular-nums">{formatDateTimeVn(log.created_at)}</span>
                    </div>
                    <div className="text-slate-600">{log.actor_name}</div>
                    {log.after_value && (
                      <div className="text-[11px] text-slate-400 truncate">
                        {log.after_value.period_code ? `Kỳ ${log.after_value.period_code}` : ''}
                        {log.after_value.mode ? ` · ${log.after_value.mode === 'summary' ? 'Bảng tổng hợp' : 'Chi tiết ngày'}` : ''}
                        {log.after_value.work_date ? `Ngày ${formatDateVn(log.after_value.work_date)} (${log.after_value.reconciled_count} NV)` : ''}
                      </div>
                    )}
                  </div>
                ))
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

export function AdminConfigView({
  shifts,
  holidays,
  policies,
  employees = [],
  currentUser = null,
  isAdmin = true,
  canManageSchedule = false,
  aiModelStatus = null,
  onSavePolicies,
  onCreateShift,
  onUpdateShift,
  onDeleteShift,
  onCreateHoliday,
  onUpdateHoliday,
  onDeleteHoliday,
  onAssignRoles,
  onActAiModel,
  onSaveGeminiConfig,
  onTestGeminiConfig,
  onNotify,
}) {
  const [adminTab, setAdminTab] = useState('shifts');
  const [policyDraft, setPolicyDraft] = useState({});
  const [shForm, setShForm] = useState({ code: '', name: '', start_time: '08:30', end_time: '17:30', grace_late_minutes: 10, grace_early_minutes: 10 });
  const [editingShift, setEditingShift] = useState(null);
  const [holForm, setHolForm] = useState({ holiday_date: '', name: '', is_paid: true });
  const [editingHoliday, setEditingHoliday] = useState(null);
  const [aiVerInput, setAiVerInput] = useState('sface-2026-v2');
  const [selectedRbacEmpId, setSelectedRbacEmpId] = useState(null);

  const geminiInfo = aiModelStatus?.gemini || null;
  const [geminiKeyInput, setGeminiKeyInput] = useState('');
  const [showGeminiKey, setShowGeminiKey] = useState(false);
  const [geminiModelInput, setGeminiModelInput] = useState('');
  const [geminiLimitInput, setGeminiLimitInput] = useState('');
  const [geminiSaving, setGeminiSaving] = useState(false);
  const [geminiTesting, setGeminiTesting] = useState(false);
  const [geminiTestResult, setGeminiTestResult] = useState(null);

  const getVal = (p) => (p.key in policyDraft ? policyDraft[p.key] : p.value);

  const selectedEmp =
    employees.find((e) => e.id === selectedRbacEmpId) ||
    employees.find((e) => currentUser && e.id === currentUser.id) ||
    employees[0];
  const activeRolesForHighlight = selectedEmp
    ? (Array.isArray(selectedEmp.roles) && selectedEmp.roles.length ? selectedEmp.roles : [selectedEmp.role])
    : [];

  const RBAC_RULES_VI = [
    {
      perm: 'Tự chấm công cá nhân, theo dõi quỹ phép & làm thêm giờ (OT)',
      desc: 'Ghi nhận lượt vào/ra, xem quỹ phép cá nhân, đăng ký làm thêm giờ.',
      r: [
        { text: 'Đầy đủ', level: 'full' },
        { text: 'Đầy đủ', level: 'full' },
        { text: 'Đầy đủ', level: 'full' },
        { text: 'Miễn CC (Xem lịch)', level: 'special' },
        { text: 'Không bắt buộc', level: 'neutral' },
      ],
    },
    {
      perm: 'Phê duyệt cấp 1 (Đơn nghỉ < 3 ngày, Đăng ký OT, Giải trình quên chấm công)',
      desc: 'Quản lý duyệt thành viên trong nhóm phụ trách; Giám đốc duyệt cho Quản lý & HR.',
      r: [
        { text: '—', level: 'none' },
        { text: 'Duyệt trong nhóm', level: 'full' },
        { text: '—', level: 'none' },
        { text: 'Duyệt QL & HR', level: 'special' },
        { text: 'Toàn quyền quản trị', level: 'admin' },
      ],
    },
    {
      perm: 'Phê duyệt cấp 2 (Đơn nghỉ dài hạn ≥ 3 ngày, Yêu cầu bổ sung chứng từ, Ủy quyền)',
      desc: 'Quản lý được nhận ủy quyền; HR thẩm định hồ sơ; Giám đốc phê duyệt chung cuộc.',
      r: [
        { text: '—', level: 'none' },
        { text: 'Nhận ủy quyền', level: 'partial' },
        { text: 'Thẩm định & Duyệt', level: 'full' },
        { text: 'Phê duyệt cuối', level: 'special' },
        { text: '—', level: 'none' },
      ],
    },
    {
      perm: 'Nghiệp vụ Chấm công bổ sung, Kiểm tra chứng từ nghỉ ốm, Thôi việc, Khóa kỳ công',
      desc: 'HR thực hiện toàn bộ nghiệp vụ kỳ công; Giám đốc kiểm tra và ủy quyền khóa sổ.',
      r: [
        { text: '—', level: 'none' },
        { text: 'Xem tiến độ nhóm', level: 'partial' },
        { text: 'Thực hiện toàn quyền', level: 'full' },
        { text: 'Xem & Cho HR khóa', level: 'special' },
        { text: '—', level: 'none' },
      ],
    },
    {
      perm: 'Báo cáo tổng hợp công lương, Cảnh báo đóng BHXH (nghỉ ≥ 14 ngày), Kỷ luật',
      desc: 'HR xuất bảng công, cảnh báo mốc BHXH; Giám đốc giám sát toàn bộ doanh nghiệp.',
      r: [
        { text: '—', level: 'none' },
        { text: '—', level: 'none' },
        { text: 'Lập & Xuất báo cáo', level: 'full' },
        { text: 'Xem toàn doanh nghiệp', level: 'special' },
        { text: '—', level: 'none' },
      ],
    },
    {
      perm: 'Hỗ trợ nhân sự tại chỗ: Cấp mã PIN khẩn cấp, Đặt lại khuôn mặt, Hủy liên kết Zalo',
      desc: 'HR hỗ trợ nhân viên khi gặp sự cố thiết bị; Admin quản trị hệ thống.',
      r: [
        { text: '—', level: 'none' },
        { text: '—', level: 'none' },
        { text: 'Hỗ trợ nhân sự', level: 'full' },
        { text: '—', level: 'none' },
        { text: 'Toàn quyền kỹ thuật', level: 'admin' },
      ],
    },
    {
      perm: 'Tra cứu & Xuất Nhật ký hoạt động hệ thống (Audit Log bảo mật bất biến)',
      desc: 'HR tra cứu nhật ký công & đơn từ; Giám đốc và Admin có toàn quyền tra cứu kiểm toán.',
      r: [
        { text: '—', level: 'none' },
        { text: '—', level: 'none' },
        { text: 'Nhật ký nghiệp vụ', level: 'partial' },
        { text: 'Toàn quyền tra cứu', level: 'special' },
        { text: 'Toàn quyền hệ thống', level: 'admin' },
      ],
    },
    {
      perm: 'Cấu hình tham số vận hành: Ca làm việc, Ngày nghỉ lễ, Quy chế chấm công, Phân quyền & Kiosk',
      desc: 'HR xem tham số & đăng ký mặt; Giám đốc xem cấu hình; Admin toàn quyền Thêm, Sửa, Xóa.',
      r: [
        { text: '—', level: 'none' },
        { text: '—', level: 'none' },
        { text: 'Xem & ĐK mặt', level: 'partial' },
        { text: 'Xem toàn bộ', level: 'special' },
        { text: 'Toàn quyền Thêm/Sửa/Xóa', level: 'admin' },
      ],
    },
  ];

  const roleKeys = ['employee', 'manager', 'hr', 'director', 'admin'];
  const allowScheduleEdit = isAdmin || canManageSchedule;

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-xl font-semibold text-slate-900">Thiết lập Hệ thống</h1>
      </div>

      <div className="border-b border-slate-200 flex items-center gap-6 text-sm overflow-x-auto">
        {[
          { id: 'shifts', label: 'Ca làm việc' },
          { id: 'holidays', label: 'Lịch lễ' },
          ...(isAdmin ? [{ id: 'params', label: 'Tham số Quy chế' }] : []),
          { id: 'rbac', label: 'Vai trò' },
          ...(isAdmin ? [{ id: 'ai', label: 'Mô hình AI & Vector' }] : []),
        ].map((t) => (
          <button
            key={t.id}
            onClick={() => setAdminTab(t.id)}
            className={`pb-3 font-medium border-b-2 whitespace-nowrap transition-colors ${
              adminTab === t.id ? 'border-orange-600 text-orange-600' : 'border-transparent text-slate-500 hover:text-slate-800'
            }`}
          >
            {t.label}
          </button>
        ))}
      </div>

      {adminTab === 'shifts' && (
        <div className="bg-white rounded-xl border border-slate-200 p-5 shadow-xs space-y-4 max-w-4xl">
          <div className="flex items-center justify-between">
            <h2 className="text-sm font-semibold text-slate-900">Danh mục Ca làm việc ({shifts.length})</h2>
          </div>

          <div className="space-y-2.5 text-xs">
            {shifts.map((s) => (
              <div key={s.id} className="p-3.5 rounded-lg border border-slate-200 flex flex-wrap items-center justify-between gap-3 hover:bg-slate-50/70 transition-colors">
                <div className="flex-1 min-w-[200px]">
                  <div className="font-semibold text-slate-900 text-sm flex items-center gap-2">
                    {s.code} — {s.name}
                    {!s.is_active && <span className="text-[10px] px-1.5 py-0.5 rounded bg-red-100 text-red-700">Ngừng kích hoạt</span>}
                    {s.is_night_shift && <span className="text-[10px] px-1.5 py-0.5 rounded bg-purple-100 text-purple-700">Ca đêm</span>}
                  </div>
                  <div className="text-slate-500 mt-1 flex flex-wrap gap-3">
                    <span>Giờ làm: <strong className="text-slate-700 tabular-nums">{String(s.start_time).slice(0, 5)} – {String(s.end_time).slice(0, 5)}</strong></span>
                    <span>Dung sai: muộn <strong>{s.grace_late_minutes || 10}p</strong> / sớm <strong>{s.grace_early_minutes || 10}p</strong></span>
                  </div>
                </div>

                <div className="flex items-center gap-2">
                  {allowScheduleEdit && (
                    <>
                      <button
                        onClick={() => setEditingShift(s)}
                        className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-md border border-slate-300 bg-white text-slate-700 font-medium hover:bg-slate-100"
                      >
                        <Edit2 className="w-3 h-3 text-slate-500" />
                        Sửa
                      </button>
                      <button
                        onClick={() => {
                          if (confirm(`Bạn có chắc chắn muốn xóa/vô hiệu hóa ca "${s.name}" (${s.code})?`)) {
                            onDeleteShift && onDeleteShift(s.id, s.name);
                          }
                        }}
                        className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-md border border-red-200 bg-red-50 text-red-700 font-medium hover:bg-red-100"
                      >
                        <Trash2 className="w-3 h-3 text-red-500" />
                        Xóa
                      </button>
                    </>
                  )}
                </div>
              </div>
            ))}
          </div>

          {/* Form Sửa Ca Inline */}
          {editingShift && (
            <div className="p-4 rounded-xl border border-orange-200 bg-orange-50/40 space-y-3">
              <div className="flex items-center justify-between text-xs font-semibold text-orange-900">
                <span>Chỉnh sửa Ca làm việc: {editingShift.code}</span>
                <button onClick={() => setEditingShift(null)} className="text-slate-400 hover:text-slate-600"><X className="w-4 h-4" /></button>
              </div>
              <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 text-xs">
                <div>
                  <label className="text-[11px] text-slate-600 block mb-1">Mã ca</label>
                  <input value={editingShift.code} onChange={(e) => setEditingShift({ ...editingShift, code: e.target.value })} className="w-full px-2.5 py-1.5 border border-slate-300 rounded-lg bg-white" />
                </div>
                <div className="sm:col-span-2">
                  <label className="text-[11px] text-slate-600 block mb-1">Tên ca</label>
                  <input value={editingShift.name} onChange={(e) => setEditingShift({ ...editingShift, name: e.target.value })} className="w-full px-2.5 py-1.5 border border-slate-300 rounded-lg bg-white" />
                </div>
                <div>
                  <label className="text-[11px] text-slate-600 block mb-1">Giờ vào</label>
                  <input type="time" value={String(editingShift.start_time).slice(0, 5)} onChange={(e) => setEditingShift({ ...editingShift, start_time: e.target.value })} className="w-full px-2.5 py-1.5 border border-slate-300 rounded-lg bg-white" />
                </div>
                <div>
                  <label className="text-[11px] text-slate-600 block mb-1">Giờ ra</label>
                  <input type="time" value={String(editingShift.end_time).slice(0, 5)} onChange={(e) => setEditingShift({ ...editingShift, end_time: e.target.value })} className="w-full px-2.5 py-1.5 border border-slate-300 rounded-lg bg-white" />
                </div>
                <div>
                  <label className="text-[11px] text-slate-600 block mb-1">Dung sai muộn (phút)</label>
                  <input type="number" value={editingShift.grace_late_minutes || 0} onChange={(e) => setEditingShift({ ...editingShift, grace_late_minutes: Number(e.target.value) })} className="w-full px-2.5 py-1.5 border border-slate-300 rounded-lg bg-white" />
                </div>
                <div>
                  <label className="text-[11px] text-slate-600 block mb-1">Dung sai sớm (phút)</label>
                  <input type="number" value={editingShift.grace_early_minutes || 0} onChange={(e) => setEditingShift({ ...editingShift, grace_early_minutes: Number(e.target.value) })} className="w-full px-2.5 py-1.5 border border-slate-300 rounded-lg bg-white" />
                </div>
              </div>
              <div className="flex justify-end gap-2 pt-2">
                <button onClick={() => setEditingShift(null)} className="px-3 py-1.5 rounded-lg border border-slate-300 bg-white text-xs text-slate-600 hover:bg-slate-50">Hủy</button>
                <button
                  onClick={() => {
                    const st = String(editingShift.start_time).slice(0, 5);
                    const et = String(editingShift.end_time).slice(0, 5);
                    onUpdateShift && onUpdateShift(editingShift.id, {
                      code: editingShift.code,
                      name: editingShift.name,
                      start_time: st.length === 5 ? `${st}:00` : st,
                      end_time: et.length === 5 ? `${et}:00` : et,
                      grace_late_minutes: editingShift.grace_late_minutes,
                      grace_early_minutes: editingShift.grace_early_minutes,
                    });
                    setEditingShift(null);
                  }}
                  className="px-4 py-1.5 rounded-lg bg-orange-600 text-white text-xs font-medium hover:bg-orange-700"
                >
                  Lưu thay đổi
                </button>
              </div>
            </div>
          )}

          {/* Form Thêm Ca Mới */}
          {allowScheduleEdit && !editingShift && (
            <div className="pt-4 border-t border-slate-100 space-y-3">
              <div className="font-semibold text-slate-900 text-xs">+ Thêm Ca Làm Việc Mới</div>
              <div className="grid grid-cols-2 sm:grid-cols-6 gap-2 text-xs">
                <input placeholder="Mã ca (VD: CA_CHIEU)" value={shForm.code} onChange={(e) => setShForm({ ...shForm, code: e.target.value })} className="px-2.5 py-1.5 border border-slate-300 rounded-lg" />
                <input placeholder="Tên ca (VD: Ca Chiều)" value={shForm.name} onChange={(e) => setShForm({ ...shForm, name: e.target.value })} className="sm:col-span-2 px-2.5 py-1.5 border border-slate-300 rounded-lg" />
                <input type="time" title="Giờ bắt đầu" value={shForm.start_time} onChange={(e) => setShForm({ ...shForm, start_time: e.target.value })} className="px-2.5 py-1.5 border border-slate-300 rounded-lg" />
                <input type="time" title="Giờ kết thúc" value={shForm.end_time} onChange={(e) => setShForm({ ...shForm, end_time: e.target.value })} className="px-2.5 py-1.5 border border-slate-300 rounded-lg" />
                <button
                  onClick={() => {
                    if (!shForm.code.trim() || !shForm.name.trim()) return;
                    onCreateShift({
                      ...shForm,
                      start_time: `${shForm.start_time}:00`,
                      end_time: `${shForm.end_time}:00`,
                    });
                    setShForm({ code: '', name: '', start_time: '08:30', end_time: '17:30', grace_late_minutes: 10, grace_early_minutes: 10 });
                  }}
                  className="px-3.5 py-1.5 rounded-lg bg-orange-600 text-white text-xs font-medium hover:bg-orange-700"
                >
                  Thêm ca
                </button>
              </div>
            </div>
          )}
        </div>
      )}

      {adminTab === 'holidays' && (
        <div className="bg-white rounded-xl border border-slate-200 p-5 shadow-xs space-y-4 max-w-4xl">
          <div className="flex items-center justify-between">
            <h2 className="text-sm font-semibold text-slate-900">Lịch Nghỉ Lễ Công Ty ({holidays.length})</h2>
          </div>

          <div className="divide-y divide-slate-100 text-xs">
            {holidays.length === 0 && (
              <div className="py-6 text-center text-slate-400">Chưa có ngày nghỉ lễ nào.</div>
            )}
            {holidays.map((h) => (
              <div key={h.id} className="py-3 flex flex-wrap items-center justify-between gap-3 hover:bg-slate-50/70 px-2 rounded-lg transition-colors">
                <div className="flex items-center gap-3">
                  <div className="font-semibold text-orange-600 tabular-nums w-24">{formatDateVn(h.holiday_date)}</div>
                  <div>
                    <div className="font-medium text-slate-900 text-sm">{h.name}</div>
                    <span className={`inline-block mt-0.5 text-[10px] px-2 py-0.5 rounded-md font-medium ${h.is_paid ? 'bg-emerald-50 text-emerald-700' : 'bg-slate-100 text-slate-600'}`}>
                      {h.is_paid ? 'Hưởng nguyên lương' : 'Không hưởng lương'}
                    </span>
                  </div>
                </div>

                {allowScheduleEdit && (
                  <div className="flex items-center gap-2">
                    <button
                      onClick={() => setEditingHoliday({ ...h })}
                      className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-md border border-slate-300 bg-white text-slate-700 font-medium hover:bg-slate-100"
                    >
                      <Edit2 className="w-3 h-3 text-slate-500" />
                      Sửa
                    </button>
                    <button
                      onClick={async () => {
                        if (confirm(`Bạn có chắc chắn muốn xóa ngày lễ "${h.name}" (${formatDateVn(h.holiday_date)})?`)) {
                          if (onDeleteHoliday) await onDeleteHoliday(h.id, h.name);
                        }
                      }}
                      className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-md border border-red-200 bg-red-50 text-red-700 font-medium hover:bg-red-100"
                    >
                      <Trash2 className="w-3 h-3 text-red-500" />
                      Xóa
                    </button>
                  </div>
                )}
              </div>
            ))}
          </div>

          {/* Form Sửa Ngày Lễ Inline */}
          {allowScheduleEdit && editingHoliday && (
            <div className="p-4 rounded-xl border border-orange-200 bg-orange-50/40 space-y-3">
              <div className="flex items-center justify-between text-xs font-semibold text-orange-900">
                <span>Chỉnh sửa Ngày lễ: {editingHoliday.name}</span>
                <button onClick={() => setEditingHoliday(null)} className="text-slate-400 hover:text-slate-600"><X className="w-4 h-4" /></button>
              </div>
              <div className="grid grid-cols-1 sm:grid-cols-4 gap-2 text-xs">
                <input type="date" value={editingHoliday.holiday_date} onChange={(e) => setEditingHoliday({ ...editingHoliday, holiday_date: e.target.value })} className="px-2.5 py-1.5 border border-slate-300 rounded-lg bg-white" />
                <input placeholder="Tên ngày lễ" value={editingHoliday.name} onChange={(e) => setEditingHoliday({ ...editingHoliday, name: e.target.value })} className="sm:col-span-2 px-2.5 py-1.5 border border-slate-300 rounded-lg bg-white" />
                <label className="flex items-center gap-2 px-2.5 py-1.5 border border-slate-300 rounded-lg bg-white cursor-pointer">
                  <input type="checkbox" checked={editingHoliday.is_paid} onChange={(e) => setEditingHoliday({ ...editingHoliday, is_paid: e.target.checked })} className="accent-orange-600" />
                  <span className="text-slate-700">Hưởng lương</span>
                </label>
              </div>
              <div className="flex justify-end gap-2 pt-2">
                <button onClick={() => setEditingHoliday(null)} className="px-3 py-1.5 rounded-lg border border-slate-300 bg-white text-xs text-slate-600 hover:bg-slate-50">Hủy</button>
                <button
                  onClick={async () => {
                    if (!editingHoliday.holiday_date || !editingHoliday.name.trim()) {
                      onNotify && onNotify('Vui lòng nhập đầy đủ ngày và tên ngày lễ.', 'error');
                      return;
                    }
                    const ok = onUpdateHoliday
                      ? await onUpdateHoliday(editingHoliday.id, {
                          holiday_date: editingHoliday.holiday_date,
                          name: editingHoliday.name.trim(),
                          is_paid: editingHoliday.is_paid,
                        })
                      : false;
                    if (ok !== false) setEditingHoliday(null);
                  }}
                  className="px-4 py-1.5 rounded-lg bg-orange-600 text-white text-xs font-medium hover:bg-orange-700"
                >
                  Lưu thay đổi
                </button>
              </div>
            </div>
          )}

          {/* Form Thêm Ngày Lễ Mới */}
          {allowScheduleEdit && !editingHoliday && (
            <div className="pt-4 border-t border-slate-100 flex flex-wrap gap-2 text-xs">
              <input type="date" value={holForm.holiday_date} onChange={(e) => setHolForm({ ...holForm, holiday_date: e.target.value })} className="px-2.5 py-1.5 border border-slate-300 rounded-lg" />
              <input placeholder="Tên ngày lễ mới (VD: Giỗ Tổ Hùng Vương)" value={holForm.name} onChange={(e) => setHolForm({ ...holForm, name: e.target.value })} className="flex-1 min-w-[200px] px-2.5 py-1.5 border border-slate-300 rounded-lg" />
              <label className="flex items-center gap-1.5 px-3 py-1.5 border border-slate-300 rounded-lg bg-white cursor-pointer">
                <input type="checkbox" checked={holForm.is_paid} onChange={(e) => setHolForm({ ...holForm, is_paid: e.target.checked })} className="accent-orange-600" />
                <span>Hưởng lương</span>
              </label>
              <button
                onClick={async () => {
                  if (!holForm.holiday_date || !holForm.name.trim()) {
                    onNotify && onNotify('Vui lòng chọn ngày và nhập tên ngày lễ.', 'error');
                    return;
                  }
                  const ok = onCreateHoliday ? await onCreateHoliday({ ...holForm, name: holForm.name.trim() }) : false;
                  if (ok !== false) setHolForm({ holiday_date: '', name: '', is_paid: true });
                }}
                className="px-4 py-1.5 rounded-lg bg-orange-600 text-white font-medium hover:bg-orange-700"
              >
                + Thêm ngày lễ
              </button>
            </div>
          )}
        </div>
      )}

      {adminTab === 'params' && isAdmin && (
        <div className="bg-white rounded-xl border border-slate-200 shadow-xs overflow-hidden">
          <div className="px-5 py-3.5 border-b border-slate-200 flex items-center justify-between">
            <span className="text-sm font-semibold text-slate-900">Bảng Tham số Động ({policies.length} tham số)</span>
            {isAdmin && (
              <button
                onClick={() => {
                  onSavePolicies(policyDraft);
                  setPolicyDraft({});
                }}
                className="inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-lg bg-orange-600 text-white text-xs font-medium hover:bg-orange-700"
              >
                <Save className="w-3.5 h-3.5" />
                Lưu thay đổi
              </button>
            )}
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-left border-collapse text-sm">
              <thead>
                <tr className="border-b border-slate-200 bg-slate-50/80 text-xs font-semibold text-slate-500 uppercase">
                  <th className="py-3 px-4">Nhóm</th>
                  <th className="py-3 px-4">Tham số</th>
                  <th className="py-3 px-4">Giá trị</th>
                  <th className="py-3 px-4">Đơn vị</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {policies.map((p) => (
                  <tr key={p.key} className="hover:bg-slate-50/70">
                    <td className="py-2.5 px-4 text-xs font-medium text-slate-500">{p.group_name}</td>
                    <td className="py-2.5 px-4">
                      <div className="font-medium text-slate-900 text-xs">{p.label}</div>
                      <div className="text-[11px] font-mono text-slate-400">{p.key}</div>
                    </td>
                    <td className="py-2.5 px-4">
                      {p.value_type === 'bool' ? (
                        <input
                          type="checkbox"
                          disabled={!isAdmin}
                          checked={Boolean(getVal(p))}
                          onChange={(e) => setPolicyDraft({ ...policyDraft, [p.key]: e.target.checked })}
                          className="w-4 h-4 accent-orange-600"
                        />
                      ) : (
                        <input
                          type={p.value_type === 'int' || p.value_type === 'float' ? 'number' : 'text'}
                          disabled={!isAdmin}
                          step={p.value_type === 'float' ? '0.01' : '1'}
                          value={getVal(p)}
                          onChange={(e) => setPolicyDraft({ ...policyDraft, [p.key]: e.target.value })}
                          className="w-28 px-2.5 py-1 border border-slate-300 rounded-md text-xs font-mono text-right disabled:bg-slate-50"
                        />
                      )}
                    </td>
                    <td className="py-2.5 px-4 text-xs text-slate-500">{p.unit || '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {adminTab === 'rbac' && (
        <div className="space-y-6">
          <div className="bg-white rounded-xl border border-slate-200 shadow-xs overflow-hidden">
            <div className="px-5 py-3.5 border-b border-slate-200 flex flex-wrap items-center justify-between gap-2 bg-slate-50/80">
              <div className="font-semibold text-sm text-slate-900">Quyền hạn theo vai trò</div>
              {selectedEmp && (
                <div className="text-xs text-slate-600 flex items-center gap-1.5 bg-amber-100/70 border border-amber-300 px-2.5 py-1 rounded-md">
                  <strong className="text-amber-900 font-semibold">{selectedEmp.employee_code} — {selectedEmp.full_name}</strong>
                  <span className="text-amber-700">({activeRolesForHighlight.map((r) => ROLE_LABELS_VI[r] || r).join(', ')})</span>
                </div>
              )}
            </div>
            <div className="overflow-x-auto">
              <table className="w-full text-left border-collapse text-sm">
                <thead>
                  <tr className="border-b border-slate-200 bg-slate-50 text-xs font-semibold text-slate-500 uppercase">
                    <th className="py-3 px-4 min-w-[260px]">Chức năng</th>
                    {roleKeys.map((rk) => {
                      const isHighlighted = activeRolesForHighlight.includes(rk);
                      return (
                        <th
                          key={rk}
                          className={`py-3 px-3 text-center transition-colors ${
                            isHighlighted ? 'bg-amber-100 text-amber-900 font-bold border-b-2 border-amber-600' : ''
                          }`}
                        >
                          {ROLE_LABELS_VI[rk]}
                        </th>
                      );
                    })}
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100 text-xs">
                  {RBAC_RULES_VI.map((row, rIdx) => (
                    <tr key={rIdx} className="hover:bg-slate-50/70">
                      <td className="py-3 px-4 font-medium text-slate-900">{row.perm}</td>
                      {row.r.map((cell, cIdx) => {
                        const rk = roleKeys[cIdx];
                        const isColActive = activeRolesForHighlight.includes(rk);
                        return (
                          <td
                            key={cIdx}
                            className={`py-3 px-3 text-center transition-colors ${
                              isColActive ? 'bg-amber-50/40 font-semibold' : ''
                            }`}
                          >
                            {cell.text === '—' ? (
                              <span className="text-slate-300">—</span>
                            ) : (
                              <span
                                className={`inline-block px-2.5 py-1 rounded-md text-[11px] font-medium leading-tight ${
                                  cell.level === 'admin'
                                    ? 'bg-purple-100 text-purple-800 border border-purple-200'
                                    : cell.level === 'special'
                                    ? 'bg-blue-100 text-blue-800 border border-blue-200'
                                    : cell.level === 'partial'
                                    ? 'bg-orange-100 text-orange-800 border border-orange-200'
                                    : 'bg-emerald-100 text-emerald-800 border border-emerald-200'
                                }`}
                              >
                                {cell.text}
                              </span>
                            )}
                          </td>
                        );
                      })}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>

          {employees.length > 0 && (
            <div className="bg-white rounded-xl border border-slate-200 shadow-xs overflow-hidden">
              <div className="px-5 py-3.5 border-b border-slate-200 bg-slate-50/80">
                <div className="font-semibold text-sm text-slate-900">Phân quyền tài khoản</div>
              </div>
              <div className="overflow-x-auto max-h-[500px]">
                <table className="w-full text-left border-collapse text-xs">
                  <thead className="sticky top-0 bg-slate-50 z-10 shadow-2xs">
                    <tr className="border-b border-slate-200 text-slate-500 uppercase">
                      <th className="py-2.5 px-4 min-w-[200px]">Tài khoản</th>
                      <th className="py-2.5 px-4 min-w-[140px]">Chức danh</th>
                      {roleKeys.map((rk) => (
                        <th key={rk} className="py-2.5 px-3 text-center">{ROLE_LABELS_VI[rk]}</th>
                      ))}
                      <th className="py-2.5 px-3 text-center">Miễn CC</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {employees.map((e) => {
                      const curRoles = Array.isArray(e.roles) && e.roles.length ? e.roles : [e.role];
                      const isSelected = e.id === (selectedRbacEmpId || (selectedEmp && selectedEmp.id));
                      return (
                        <tr
                          key={e.id}
                          onClick={() => setSelectedRbacEmpId(e.id)}
                          className={`cursor-pointer transition-colors ${
                            isSelected ? 'bg-amber-50/80 font-medium' : 'hover:bg-slate-50/70'
                          }`}
                        >
                          <td className="py-2.5 px-4 font-medium text-slate-900">
                            <div className="flex items-center gap-2">
                              {isSelected && <span className="w-1.5 h-1.5 rounded-full bg-amber-500"></span>}
                              <span>{e.employee_code} — {e.full_name}</span>
                              {e.is_system_account && <span className="text-[10px] px-1.5 py-0.5 rounded bg-slate-200 text-slate-700">Hệ thống</span>}
                            </div>
                          </td>
                          <td className="py-2.5 px-4 text-slate-600">{e.role_title || ROLE_LABELS_VI[e.role]}</td>
                          {roleKeys.map((rk) => {
                            const has = curRoles.includes(rk);
                            return (
                              <td key={rk} className="py-2.5 px-3 text-center" onClick={(ev) => ev.stopPropagation()}>
                                <input
                                  type="checkbox"
                                  disabled={!isAdmin}
                                  checked={has}
                                  onChange={() => {
                                    if (!onAssignRoles) return;
                                    const next = has ? curRoles.filter((x) => x !== rk) : [...curRoles, rk];
                                    if (next.length === 0) return;
                                    onAssignRoles(e.id, next, e.exempt_attendance);
                                  }}
                                  className="w-4 h-4 accent-orange-600 cursor-pointer"
                                />
                              </td>
                            );
                          })}
                          <td className="py-2.5 px-3 text-center" onClick={(ev) => ev.stopPropagation()}>
                            <input
                              type="checkbox"
                              disabled={!isAdmin}
                              checked={Boolean(e.exempt_attendance)}
                              onChange={(ev) => onAssignRoles && onAssignRoles(e.id, curRoles, ev.target.checked)}
                              className="w-4 h-4 accent-orange-600 cursor-pointer"
                            />
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </div>
          )}
        </div>
      )}

      {adminTab === 'ai' && isAdmin && (() => {
        const g = geminiInfo || {};
        const usage = g.usage || {};
        const reqToday = Number(usage.requests_today || 0);
        const dailyLimit = Number(g.daily_limit || 1500);
        const pct = Math.min(100, Math.round((reqToday / Math.max(1, dailyLimit)) * 100));
        const activeModel = geminiModelInput || g.model || 'gemini-2.5-flash';
        const activeLimit = geminiLimitInput !== '' ? geminiLimitInput : String(dailyLimit);
        const mInfo = geminiTestResult?.model_info || g.model_info || null;
        const isQuotaErr = geminiTestResult?.status === 'quota_exceeded' || Boolean(usage.last_quota_exceeded_at && usage.last_error);
        const fmtNum = (n) => (n != null ? Number(n).toLocaleString('vi-VN') : '—');

        const GEMINI_MODELS = [
          'gemini-2.5-flash',
          'gemini-2.5-flash-lite',
          'gemini-2.5-pro',
          'gemini-2.0-flash',
        ];

        return (
          <div className="space-y-5 max-w-3xl text-xs">
            {/* Card 1: Gemini API & Quota */}
            <div className="bg-white rounded-xl border border-slate-200 p-5 shadow-xs space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h2 className="text-sm font-semibold text-slate-900">Gemini API &amp; Quota</h2>
                <div className="flex items-center gap-2.5">
                  {isQuotaErr && <StatusBadge status="rejected" text="Hết Quota" />}
                  {!g.configured && <StatusBadge status="late" text="Chưa có Key" />}
                  <a
                    href="https://aistudio.google.com/apikey"
                    target="_blank"
                    rel="noreferrer"
                    className="inline-flex items-center gap-1 text-[11px] font-medium text-orange-600 hover:underline"
                  >
                    AI Studio <ExternalLink className="w-3 h-3" />
                  </a>
                </div>
              </div>

              {/* Quota & Usage Metrics */}
              <div className="grid grid-cols-3 gap-3 p-3.5 rounded-xl bg-slate-50 border border-slate-200">
                <div>
                  <div className="flex items-center justify-between text-slate-500">
                    <span>Quota hôm nay</span>
                    <span className="font-semibold text-slate-700 tabular-nums">{pct}%</span>
                  </div>
                  <div className="text-sm font-semibold text-slate-900 mt-1 tabular-nums">
                    {fmtNum(reqToday)} / {fmtNum(dailyLimit)}
                  </div>
                  <div className="w-full h-1.5 bg-slate-200 rounded-full overflow-hidden mt-1.5">
                    <div
                      className={`h-full rounded-full transition-all ${pct >= 90 ? 'bg-red-500' : pct >= 70 ? 'bg-amber-500' : 'bg-emerald-500'}`}
                      style={{ width: `${pct}%` }}
                    />
                  </div>
                </div>

                <div className="border-l border-slate-200 pl-3">
                  <div className="text-slate-500">Token hôm nay</div>
                  <div className="text-sm font-semibold text-slate-900 mt-1 tabular-nums">
                    {fmtNum(usage.tokens_today || 0)}
                  </div>
                </div>

                <div className="border-l border-slate-200 pl-3">
                  <div className="text-slate-500">Model</div>
                  <div className="text-sm font-semibold font-mono text-slate-900 mt-1 truncate">
                    {g.model || 'gemini-2.5-flash'}
                  </div>
                  {mInfo && (
                    <div className="text-[11px] text-slate-500 mt-0.5 tabular-nums">
                      {fmtNum(mInfo.input_token_limit)} / {fmtNum(mInfo.output_token_limit)}
                    </div>
                  )}
                </div>
              </div>

              {/* API Key & Model Config Form */}
              <div className="grid grid-cols-1 md:grid-cols-12 gap-3">
                <div className="md:col-span-6">
                  <label className="block font-medium text-slate-700 mb-1">
                    API Key {g.masked_key && <span className="font-mono font-normal text-slate-400">({g.masked_key})</span>}
                  </label>
                  <div className="relative">
                    <input
                      type={showGeminiKey ? 'text' : 'password'}
                      value={geminiKeyInput}
                      onChange={(e) => setGeminiKeyInput(e.target.value)}
                      placeholder="AIzaSy..."
                      autoComplete="off"
                      className="w-full pl-3 pr-9 py-2 border border-slate-300 rounded-lg font-mono focus:outline-none focus:border-orange-500"
                    />
                    <button
                      type="button"
                      onClick={() => setShowGeminiKey((v) => !v)}
                      className="absolute right-2.5 top-1/2 -translate-y-1/2 text-slate-400 hover:text-slate-600"
                      title={showGeminiKey ? 'Ẩn key' : 'Hiện key'}
                    >
                      {showGeminiKey ? <EyeOff className="w-3.5 h-3.5" /> : <Eye className="w-3.5 h-3.5" />}
                    </button>
                  </div>
                </div>

                <div className="md:col-span-4">
                  <label className="block font-medium text-slate-700 mb-1">Model</label>
                  <select
                    value={GEMINI_MODELS.includes(activeModel) ? activeModel : '__custom__'}
                    onChange={(e) => {
                      if (e.target.value !== '__custom__') setGeminiModelInput(e.target.value);
                    }}
                    className="w-full px-3 py-2 border border-slate-300 rounded-lg bg-white font-mono"
                  >
                    {GEMINI_MODELS.map((m) => (
                      <option key={m} value={m}>{m}</option>
                    ))}
                    {!GEMINI_MODELS.includes(activeModel) && (
                      <option value="__custom__">{activeModel}</option>
                    )}
                  </select>
                </div>

                <div className="md:col-span-2">
                  <label className="block font-medium text-slate-700 mb-1">Hạn mức/ngày</label>
                  <input
                    type="number"
                    min="1"
                    value={activeLimit}
                    onChange={(e) => setGeminiLimitInput(e.target.value)}
                    className="w-full px-3 py-2 border border-slate-300 rounded-lg tabular-nums"
                  />
                </div>
              </div>

              <div className="flex flex-wrap items-center gap-2">
                <button
                  disabled={geminiSaving}
                  onClick={async () => {
                    if (!onSaveGeminiConfig) return;
                    setGeminiSaving(true);
                    try {
                      await onSaveGeminiConfig({
                        api_key: geminiKeyInput.trim() || undefined,
                        model: activeModel,
                        daily_limit: Number(activeLimit) || 1500,
                      });
                      setGeminiKeyInput('');
                      setGeminiTestResult(null);
                    } finally {
                      setGeminiSaving(false);
                    }
                  }}
                  className="px-3.5 py-2 rounded-lg bg-orange-600 text-white font-medium hover:bg-orange-700 disabled:opacity-50"
                >
                  {geminiSaving ? 'Đang lưu...' : 'Lưu'}
                </button>

                <button
                  disabled={geminiTesting}
                  onClick={async () => {
                    if (!onTestGeminiConfig) return;
                    setGeminiTesting(true);
                    try {
                      const res = await onTestGeminiConfig();
                      setGeminiTestResult(res);
                    } finally {
                      setGeminiTesting(false);
                    }
                  }}
                  className="px-3.5 py-2 rounded-lg border border-slate-300 bg-white font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
                >
                  {geminiTesting ? 'Đang kiểm tra...' : 'Kiểm tra'}
                </button>

                {g.source === 'database' && (
                  <button
                    disabled={geminiSaving}
                    onClick={async () => {
                      if (!onSaveGeminiConfig || !confirm('Xóa API Key đang lưu?')) return;
                      setGeminiSaving(true);
                      try {
                        await onSaveGeminiConfig({ clear_api_key: true });
                        setGeminiKeyInput('');
                        setGeminiTestResult(null);
                      } finally {
                        setGeminiSaving(false);
                      }
                    }}
                    className="px-3 py-2 rounded-lg border border-red-200 bg-red-50 font-medium text-red-700 hover:bg-red-100 disabled:opacity-50"
                  >
                    Xóa key
                  </button>
                )}
              </div>

              {geminiTestResult && (
                <div
                  className={`px-3 py-2 rounded-lg border text-xs flex items-center justify-between gap-2 ${
                    geminiTestResult.ok
                      ? 'bg-emerald-50 border-emerald-200 text-emerald-800'
                      : 'bg-red-50 border-red-200 text-red-800'
                  }`}
                >
                  <span>{geminiTestResult.message}</span>
                  {geminiTestResult.latency_ms != null && (
                    <span className="font-mono text-[11px] opacity-80">{geminiTestResult.latency_ms} ms</span>
                  )}
                </div>
              )}

              {usage.last_error && !geminiTestResult && (
                <div className="px-3 py-2 rounded-lg border border-amber-200 bg-amber-50 text-amber-800 text-[11px]">
                  {usage.last_error}
                </div>
              )}
            </div>

            {/* Card 2: Face Recognition & Vector */}
            <div className="bg-white rounded-xl border border-slate-200 p-5 shadow-xs space-y-4">
              <h2 className="text-sm font-semibold text-slate-900">Nhận diện Khuôn mặt &amp; Mã hóa lại Vector</h2>
              <div className="grid grid-cols-2 gap-4 p-4 rounded-xl bg-slate-50 border border-slate-200">
                <div>
                  <div className="text-slate-500">Phiên bản đang chạy</div>
                  <div className="text-base font-semibold font-mono text-slate-900 mt-1">{aiModelStatus?.model_version || 'sface-2023'}</div>
                </div>
                <div>
                  <div className="text-slate-500">Trạng thái mã hóa vector</div>
                  <div className="mt-1"><StatusBadge status={aiModelStatus?.reencrypt_status === 'running' ? 'on_time' : 'neutral'} text={aiModelStatus?.reencrypt_status || 'idle'} /></div>
                </div>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <input
                  value={aiVerInput}
                  onChange={(e) => setAiVerInput(e.target.value)}
                  placeholder="Tên phiên bản mới (VD: sface-2026-v2)"
                  className="flex-1 px-3 py-2 border border-slate-300 rounded-lg font-mono"
                />
                <button onClick={() => onActAiModel && onActAiModel('upgrade', aiVerInput)} className="px-3.5 py-2 rounded-lg bg-orange-600 text-white font-medium hover:bg-orange-700">
                  Nâng cấp &amp; Mã hóa lại
                </button>
                <button onClick={() => onActAiModel && onActAiModel('pause')} className="px-3.5 py-2 rounded-lg border border-slate-300 bg-white font-medium text-slate-700 hover:bg-slate-50">
                  Tạm dừng
                </button>
                <button onClick={() => onActAiModel && onActAiModel('rollback', 'sface-2023')} className="px-3.5 py-2 rounded-lg border border-red-200 bg-red-50 font-medium text-red-700 hover:bg-red-100">
                  Quay lại bản cũ
                </button>
              </div>
            </div>
          </div>
        );
      })()}
    </div>
  );
}

export function AdminKiosksAndAuditView({
  mode, // 'kiosks' | 'audit'
  kiosks,
  auditLogs,
  onSyncDevice,
  onCreateDevice,
  onUpdateDevice,
  onDeleteDevice,
  onOpenKioskMode,
}) {
  const [auditFilter, setAuditFilter] = useState('');
  const [devForm, setDevForm] = useState({ device_code: '', name: '', location: '' });
  const [editingDevice, setEditingDevice] = useState(null);

  if (mode === 'kiosks') {
    const onlineCount = kiosks.filter((k) => k.status === 'online').length;
    return (
      <div className="space-y-6">
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
          <h1 className="text-xl font-semibold text-slate-900">Thiết bị Kiosk / Camera</h1>
          <button
            onClick={onOpenKioskMode}
            className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg bg-slate-900 text-white text-xs font-medium hover:bg-slate-800"
          >
            <MonitorSmartphone className="w-3.5 h-3.5" />
            Mở Màn hình Kiosk
          </button>
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-3 gap-4">
          <div className="bg-white rounded-xl border border-slate-200 p-4 shadow-xs">
            <div className="text-xs text-slate-500">Kiosk trực tuyến</div>
            <div className={`text-2xl font-semibold mt-1 tabular-nums ${onlineCount < kiosks.length ? 'text-amber-600' : 'text-emerald-600'}`}>
              {onlineCount} / {kiosks.length}
            </div>
            <div className="text-xs text-slate-500 mt-1">{onlineCount < kiosks.length ? `${kiosks.length - onlineCount} ngoại tuyến` : 'Ổn định'}</div>
          </div>
          <div className="bg-white rounded-xl border border-slate-200 p-4 shadow-xs">
            <div className="text-xs text-slate-500">Tổng thiết bị</div>
            <div className="text-2xl font-semibold mt-1 tabular-nums text-slate-900">{kiosks.length}</div>
            <div className="text-xs text-slate-500 mt-1">Đầy đủ Thêm, Sửa, Xóa / Vô hiệu hóa</div>
          </div>
          <div className="bg-white rounded-xl border border-slate-200 p-4 shadow-xs">
            <div className="text-xs text-slate-500">Mô hình nhận diện</div>
            <div className="text-2xl font-semibold mt-1 tabular-nums text-slate-900">SFace + Liveness</div>
            <div className="text-xs text-emerald-600 mt-1">Mã hóa Fernet</div>
          </div>
        </div>

        {/* Form Sửa Kiosk Inline */}
        {editingDevice && (
          <div className="p-4 rounded-xl border border-orange-200 bg-orange-50/40 space-y-3 text-xs">
            <div className="flex items-center justify-between font-semibold text-orange-950">
              <span>Chỉnh sửa Thiết bị: {editingDevice.device_code}</span>
              <button onClick={() => setEditingDevice(null)} className="text-slate-400 hover:text-slate-600"><X className="w-4 h-4" /></button>
            </div>
            <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
              <div>
                <label className="text-[11px] text-slate-600 block mb-1">Tên thiết bị</label>
                <input value={editingDevice.name} onChange={(e) => setEditingDevice({ ...editingDevice, name: e.target.value })} className="w-full px-2.5 py-1.5 border border-slate-300 rounded-lg bg-white" />
              </div>
              <div>
                <label className="text-[11px] text-slate-600 block mb-1">Vị trí lắp đặt</label>
                <input value={editingDevice.location || ''} onChange={(e) => setEditingDevice({ ...editingDevice, location: e.target.value })} className="w-full px-2.5 py-1.5 border border-slate-300 rounded-lg bg-white" />
              </div>
              <div className="flex items-end pb-1.5">
                <label className="flex items-center gap-2 cursor-pointer">
                  <input type="checkbox" checked={editingDevice.is_active !== false} onChange={(e) => setEditingDevice({ ...editingDevice, is_active: e.target.checked })} className="w-4 h-4 accent-orange-600" />
                  <span className="text-slate-700 font-medium">Đang kích hoạt</span>
                </label>
              </div>
            </div>
            <div className="flex justify-end gap-2 pt-2">
              <button onClick={() => setEditingDevice(null)} className="px-3 py-1.5 rounded-lg border border-slate-300 bg-white text-slate-600 hover:bg-slate-50">Hủy</button>
              <button
                onClick={() => {
                  onUpdateDevice && onUpdateDevice(editingDevice.id, {
                    name: editingDevice.name,
                    location: editingDevice.location,
                    is_active: editingDevice.is_active !== false,
                  });
                  setEditingDevice(null);
                }}
                className="px-4 py-1.5 rounded-lg bg-orange-600 text-white font-medium hover:bg-orange-700"
              >
                Lưu thay đổi
              </button>
            </div>
          </div>
        )}

        {/* Form Thêm Kiosk */}
        {!editingDevice && (
          <div className="bg-white rounded-xl border border-slate-200 p-4 flex flex-wrap gap-2 text-xs">
            <input placeholder="Mã Kiosk (VD: KIOSK_02)" value={devForm.device_code} onChange={(e) => setDevForm({ ...devForm, device_code: e.target.value })} className="px-3 py-1.5 border border-slate-300 rounded-lg" />
            <input placeholder="Tên hiển thị (VD: Kiosk Cổng Sau)" value={devForm.name} onChange={(e) => setDevForm({ ...devForm, name: e.target.value })} className="flex-1 min-w-[200px] px-3 py-1.5 border border-slate-300 rounded-lg" />
            <input placeholder="Vị trí lắp đặt" value={devForm.location} onChange={(e) => setDevForm({ ...devForm, location: e.target.value })} className="px-3 py-1.5 border border-slate-300 rounded-lg" />
            <button
              onClick={() => {
                if (!devForm.device_code.trim() || !devForm.name.trim()) return;
                onCreateDevice(devForm);
                setDevForm({ device_code: '', name: '', location: '' });
              }}
              className="px-4 py-1.5 rounded-lg bg-orange-600 text-white font-medium hover:bg-orange-700"
            >
              + Thêm Kiosk
            </button>
          </div>
        )}

        <div className="bg-white rounded-xl border border-slate-200 shadow-xs overflow-hidden">
          <table className="w-full text-left border-collapse text-sm">
            <thead>
              <tr className="border-b border-slate-200 bg-slate-50 text-xs font-semibold text-slate-500 uppercase">
                <th className="py-3 px-4">Thiết bị</th>
                <th className="py-3 px-4">Vị trí</th>
                <th className="py-3 px-4">Trạng thái</th>
                <th className="py-3 px-4 text-right">Thao tác</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {kiosks.map((k) => (
                <tr key={k.id} className="hover:bg-slate-50/70">
                  <td className="py-3.5 px-4">
                    <div className="font-medium text-slate-900">{k.name}</div>
                    <div className="text-xs font-mono text-slate-500">{k.device_code}</div>
                  </td>
                  <td className="py-3.5 px-4 text-xs text-slate-600">{k.location || '—'}</td>
                  <td className="py-3.5 px-4">
                    <StatusBadge
                      status={k.status}
                      text={k.status === 'online' ? 'Trực tuyến' : `Offline${k.offline_minutes ? ` (${k.offline_minutes}p)` : ''}`}
                    />
                  </td>
                  <td className="py-3.5 px-4 text-right">
                    <div className="inline-flex items-center gap-1.5">
                      <button
                        onClick={() => onSyncDevice(k.id, k.name)}
                        className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg border border-slate-300 bg-white text-xs font-medium text-slate-700 hover:bg-slate-50"
                        title="Đồng bộ lại thiết bị"
                      >
                        <RefreshCw className="w-3.5 h-3.5" />
                        Đồng bộ
                      </button>
                      <button
                        onClick={() => setEditingDevice(k)}
                        className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg border border-slate-300 bg-white text-xs font-medium text-slate-700 hover:bg-slate-50"
                        title="Sửa thông tin thiết bị"
                      >
                        <Edit2 className="w-3.5 h-3.5 text-slate-500" />
                        Sửa
                      </button>
                      <button
                        onClick={() => {
                          if (confirm(`Bạn có chắc chắn muốn xóa/vô hiệu hóa thiết bị "${k.name}" (${k.device_code})?`)) {
                            onDeleteDevice && onDeleteDevice(k.id, k.name);
                          }
                        }}
                        className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg border border-red-200 bg-red-50 text-xs font-medium text-red-700 hover:bg-red-100"
                        title="Xóa/vô hiệu hóa thiết bị"
                      >
                        <Trash2 className="w-3.5 h-3.5 text-red-500" />
                        Xóa
                      </button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    );
  }

  const filteredLogs = auditLogs.filter((l) => {
    const q = auditFilter.trim().toLowerCase();
    return (
      !q ||
      (l.actor_code || '').toLowerCase().includes(q) ||
      (l.action || '').toLowerCase().includes(q) ||
      (l.reason || '').toLowerCase().includes(q)
    );
  });

  const downloadAuditCsv = async () => {
    const res = await apiFetch('/api/v1/reconciliation/audit-logs/csv');
    if (!res.ok) return;
    const blob = await res.blob();
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = 'audit_logs.csv';
    a.click();
  };

  return (
    <div className="space-y-5">
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <h1 className="text-xl font-semibold text-slate-900">Nhật ký Kiểm toán Bất biến</h1>
        <div className="flex items-center gap-2">
          <div className="relative">
            <Search className="w-3.5 h-3.5 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2" />
            <input
              value={auditFilter}
              onChange={(e) => setAuditFilter(e.target.value)}
              placeholder="Lọc tài khoản, hành động..."
              className="pl-8 pr-3 py-1.5 text-xs border border-slate-300 rounded-lg bg-white focus:outline-none focus:border-orange-500"
            />
          </div>
          <button
            onClick={downloadAuditCsv}
            className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg border border-slate-300 bg-white text-xs font-medium text-slate-700 hover:bg-slate-50"
          >
            <Download className="w-3.5 h-3.5" />
            Xuất CSV
          </button>
        </div>
      </div>

      <div className="bg-white rounded-xl border border-slate-200 shadow-xs overflow-hidden">
        <div className="overflow-x-auto">
          <table className="w-full text-left border-collapse text-sm">
            <thead>
              <tr className="border-b border-slate-200 bg-slate-50 text-xs font-semibold text-slate-500 uppercase">
                <th className="py-3 px-4">Thời gian</th>
                <th className="py-3 px-4">Tài khoản</th>
                <th className="py-3 px-4">Hành động</th>
                <th className="py-3 px-4">Chi tiết</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100 text-xs">
              {filteredLogs.map((log) => (
                <tr key={log.id} className="hover:bg-slate-50/70">
                  <td className="py-3 px-4 text-slate-500 tabular-nums whitespace-nowrap">{formatDateTimeVn(log.created_at)}</td>
                  <td className="py-3 px-4 font-mono font-semibold text-slate-800">{log.actor_code || log.actor_type}</td>
                  <td className="py-3 px-4 font-medium text-slate-900">{log.action}</td>
                  <td className="py-3 px-4 font-mono text-slate-600">{log.reason || (log.after_value ? JSON.stringify(log.after_value) : log.entity_type)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
