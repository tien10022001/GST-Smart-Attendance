import React from 'react';
import { X, CheckCircle2, AlertTriangle, XCircle, Bell } from 'lucide-react';

export const StatusBadge = ({ status, text }) => {
  const styles = {
    on_time: 'bg-emerald-50 text-emerald-700 ring-1 ring-inset ring-emerald-600/20',
    sufficient: 'bg-emerald-50 text-emerald-700 ring-1 ring-inset ring-emerald-600/20',
    approved: 'bg-emerald-50 text-emerald-700 ring-1 ring-inset ring-emerald-600/20',
    online: 'bg-emerald-50 text-emerald-700 ring-1 ring-inset ring-emerald-600/20',
    active: 'bg-emerald-50 text-emerald-700 ring-1 ring-inset ring-emerald-600/20',
    late: 'bg-amber-50 text-amber-700 ring-1 ring-inset ring-amber-600/20',
    late_or_early: 'bg-amber-50 text-amber-700 ring-1 ring-inset ring-amber-600/20',
    pending: 'bg-amber-50 text-amber-700 ring-1 ring-inset ring-amber-600/20',
    pending_approval: 'bg-amber-50 text-amber-700 ring-1 ring-inset ring-amber-600/20',
    pending_hr: 'bg-amber-50 text-amber-700 ring-1 ring-inset ring-amber-600/20',
    pending_employee_confirm: 'bg-amber-50 text-amber-700 ring-1 ring-inset ring-amber-600/20',
    pending_unpaid_confirm: 'bg-amber-50 text-amber-700 ring-1 ring-inset ring-amber-600/20',
    temp_approved: 'bg-amber-50 text-amber-700 ring-1 ring-inset ring-amber-600/20',
    asking: 'bg-blue-50 text-blue-700 ring-1 ring-inset ring-blue-600/20',
    leave: 'bg-blue-50 text-blue-700 ring-1 ring-inset ring-blue-600/20',
    approved_leave: 'bg-blue-50 text-blue-700 ring-1 ring-inset ring-blue-600/20',
    business_trip: 'bg-blue-50 text-blue-700 ring-1 ring-inset ring-blue-600/20',
    holiday_off: 'bg-blue-50 text-blue-700 ring-1 ring-inset ring-blue-600/20',
    missing: 'bg-red-50 text-red-700 ring-1 ring-inset ring-red-600/20',
    missing_punch: 'bg-red-50 text-red-700 ring-1 ring-inset ring-red-600/20',
    pending_explanation: 'bg-amber-50 text-amber-700 ring-1 ring-inset ring-amber-600/20',
    unexcused_absence: 'bg-red-50 text-red-700 ring-1 ring-inset ring-red-600/20',
    rejected: 'bg-red-50 text-red-700 ring-1 ring-inset ring-red-600/20',
    offline: 'bg-red-50 text-red-700 ring-1 ring-inset ring-red-600/20',
    neutral: 'bg-slate-100 text-slate-600 ring-1 ring-inset ring-slate-500/20',
  };
  return (
    <span className={`inline-flex items-center px-2 py-0.5 rounded-md text-xs font-medium whitespace-nowrap ${styles[status] || styles.neutral}`}>
      {text}
    </span>
  );
};

export const Drawer = ({ open, onClose, title, subtitle, children, footer }) => {
  if (!open) return null;
  return (
    <div className="fixed inset-0 z-50 flex justify-end">
      <div className="fixed inset-0 bg-slate-900/30 backdrop-blur-[1px]" onClick={onClose} />
      <div className="relative z-10 w-full max-w-lg bg-white h-full shadow-2xl border-l border-slate-200 flex flex-col">
        <div className="px-6 py-4 border-b border-slate-200 flex items-start justify-between gap-4">
          <div className="min-w-0">
            <h3 className="text-base font-semibold text-slate-900 truncate">{title}</h3>
            {subtitle && <p className="text-xs text-slate-500 mt-0.5">{subtitle}</p>}
          </div>
          <button
            onClick={onClose}
            className="p-1.5 rounded-lg text-slate-400 hover:text-slate-700 hover:bg-slate-100 transition-colors"
            aria-label="Đóng"
          >
            <X className="w-4 h-4" />
          </button>
        </div>
        <div className="flex-1 overflow-y-auto px-6 py-5">{children}</div>
        {footer && (
          <div className="px-6 py-3.5 border-t border-slate-200 bg-slate-50 flex items-center justify-end gap-2">
            {footer}
          </div>
        )}
      </div>
    </div>
  );
};

export const Modal = ({ open, onClose, title, children, footer, danger, size = 'sm' }) => {
  if (!open) return null;
  const sizeCls = {
    sm: 'max-w-md',
    md: 'max-w-lg',
    lg: 'max-w-3xl',
    xl: 'max-w-4xl',
  }[size] || 'max-w-md';
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-4">
      <div className="fixed inset-0 bg-slate-900/40 backdrop-blur-[1px]" onClick={onClose} />
      <div className={`relative z-10 w-full ${sizeCls} max-h-[90vh] flex flex-col bg-white rounded-xl shadow-xl border border-slate-200 overflow-hidden`}>
        <div className={`px-5 py-4 border-b shrink-0 flex items-center justify-between ${danger ? 'border-red-100 bg-red-50/50' : 'border-slate-200'}`}>
          <h3 className={`text-sm font-semibold ${danger ? 'text-red-900' : 'text-slate-900'}`}>{title}</h3>
          <button onClick={onClose} className="p-1 rounded-md text-slate-400 hover:text-slate-700">
            <X className="w-4 h-4" />
          </button>
        </div>
        <div className="p-5 overflow-y-auto flex-1">{children}</div>
        {footer && (
          <div className="px-5 py-3 bg-slate-50 border-t border-slate-200 shrink-0 flex items-center justify-end gap-2">
            {footer}
          </div>
        )}
      </div>
    </div>
  );
};

export const ToastContainer = ({ toasts, onDismiss }) => (
  <div className="fixed bottom-5 right-5 z-[60] flex flex-col gap-2 max-w-sm w-full pointer-events-none">
    {toasts.map((t) => (
      <div
        key={t.id}
        className={`pointer-events-auto flex items-start gap-2.5 px-4 py-3 rounded-xl shadow-lg border text-xs font-medium bg-white ${
          t.type === 'success'
            ? 'border-emerald-200 text-emerald-900'
            : t.type === 'warning'
            ? 'border-amber-200 text-amber-900'
            : t.type === 'error'
            ? 'border-red-200 text-red-900'
            : 'border-slate-200 text-slate-800'
        }`}
      >
        {t.type === 'success' && <CheckCircle2 className="w-4 h-4 text-emerald-600 shrink-0 mt-0.5" />}
        {t.type === 'warning' && <AlertTriangle className="w-4 h-4 text-amber-600 shrink-0 mt-0.5" />}
        {t.type === 'error' && <XCircle className="w-4 h-4 text-red-600 shrink-0 mt-0.5" />}
        {t.type === 'info' && <Bell className="w-4 h-4 text-blue-600 shrink-0 mt-0.5" />}
        <span className="flex-1 leading-relaxed">{t.message}</span>
        <button onClick={() => onDismiss(t.id)} className="text-slate-400 hover:text-slate-600">
          <X className="w-3.5 h-3.5" />
        </button>
      </div>
    ))}
  </div>
);
