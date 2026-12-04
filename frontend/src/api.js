const TOKEN_KEY = 'gst_token';

export function getToken() {
  return sessionStorage.getItem(TOKEN_KEY) || '';
}

export function setToken(token) {
  if (token) sessionStorage.setItem(TOKEN_KEY, token);
  else sessionStorage.removeItem(TOKEN_KEY);
}

export async function apiFetch(url, options = {}) {
  const headers = { ...(options.headers || {}) };
  if (!(options.body instanceof FormData) && !headers['Content-Type']) {
    headers['Content-Type'] = 'application/json';
  }
  const tok = getToken();
  if (tok) headers['Authorization'] = `Bearer ${tok}`;
  const res = await fetch(url, { ...options, headers });
  if (res.status === 401) {
    setToken('');
    window.dispatchEvent(new Event('gst-unauthorized'));
  }
  return res;
}

export async function apiJson(url, options = {}) {
  const res = await apiFetch(url, options);
  const text = await res.text();
  let data = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = text;
  }
  if (!res.ok) {
    const msg = (data && data.detail) || `Lỗi HTTP ${res.status}`;
    throw new Error(msg);
  }
  return data;
}

export function formatDateVn(isoOrDate) {
  if (!isoOrDate) return '—';
  const d = new Date(isoOrDate);
  if (Number.isNaN(d.getTime())) return String(isoOrDate);
  return d.toLocaleDateString('vi-VN', { day: '2-digit', month: '2-digit', year: 'numeric' });
}

export function formatDateTimeVn(isoStr) {
  if (!isoStr) return '—';
  const d = new Date(isoStr);
  if (Number.isNaN(d.getTime())) return String(isoStr);
  return d.toLocaleString('vi-VN', {
    day: '2-digit',
    month: '2-digit',
    year: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  });
}

export const ROLE_LABELS_VI = {
  employee: 'Nhân viên',
  manager: 'Quản lý',
  hr: 'HR',
  director: 'Giám đốc',
  admin: 'Admin',
};

export function hasRole(user, ...allowed) {
  if (!user) return false;
  const userRoles = Array.isArray(user.roles) && user.roles.length ? user.roles : [user.role];
  return allowed.some((r) => userRoles.includes(r));
}

export function formatRolesVi(user) {
  if (!user) return '';
  const userRoles = Array.isArray(user.roles) && user.roles.length ? user.roles : [user.role];
  return userRoles.map((r) => ROLE_LABELS_VI[r] || r).join(' + ');
}

export const RECON_STATUS_VI = {
  sufficient: 'Đủ công',
  approved_leave: 'Nghỉ phép duyệt',
  business_trip: 'Công tác',
  holiday_off: 'Nghỉ lễ',
  missing_punch: 'Thiếu lượt',
  pending_explanation: 'Chờ giải trình',
  unexcused_absence: 'Vắng KP',
  late_or_early: 'Muộn / Sớm',
  exceeded_leave_window: 'Quá giờ phép',
  conflict: 'Xung đột',
};

export const LEAVE_STATUS_VI = {
  pending_approval: 'Chờ duyệt',
  pending_employee_confirm: 'Chờ NV xác nhận',
  pending_unpaid_confirm: 'Chờ chốt tách KL',
  approved: 'Đã duyệt',
  rejected: 'Từ chối',
  cancelled: 'Đã hủy',
  expired: 'Hết hạn',
};
