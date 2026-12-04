import React, { useState, useMemo, useEffect, useCallback, useRef } from 'react';
import {
  LayoutDashboard,
  FileText,
  ShieldCheck,
  CheckSquare,
  CalendarDays,
  Building2,
  Users,
  Lock,
  Sliders,
  MonitorSmartphone,
  History,
  Bell,
  Plus,
  Clock,
  AlertTriangle,
  ScanFace,
  Send,
  Menu,
  X,
  ChevronLeft,
  ChevronRight,
  HelpCircle,
  LogOut,
  RefreshCw,
  Edit2,
  Trash2,
  UserPlus,
  UserMinus,
  UserCheck,
} from 'lucide-react';
import {
  apiFetch,
  apiJson,
  getToken,
  setToken,
  formatDateVn,
  formatDateTimeVn,
  hasRole,
  formatRolesVi,
  ROLE_LABELS_VI,
  RECON_STATUS_VI,
  LEAVE_STATUS_VI,
} from './api.js';
import { StatusBadge, Drawer, Modal, ToastContainer } from './components/UiPrimitives.jsx';
import KioskScreen from './components/KioskScreen.jsx';
import {
  HrDashboardView,
  HrEmployeesView,
  HrPayrollView,
  AdminConfigView,
  AdminKiosksAndAuditView,
} from './components/HrAdminViews.jsx';

export default function App() {
  const [user, setUser] = useState(null);
  const [booting, setBooting] = useState(Boolean(getToken()));
  const [activeNav, setActiveNav] = useState('my_overview');
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
  const [kioskMode, setKioskMode] = useState(() => window.location.pathname === '/kiosk');

  const [loginCode, setLoginCode] = useState('');
  const [loginPass, setLoginPass] = useState('');
  const [loginErr, setLoginErr] = useState('');

  const [clientCfg, setClientCfg] = useState({
    default_shift_start: '08:30',
    default_morning_end: '12:00',
    default_afternoon_start: '13:30',
    default_shift_end: '17:30',
    portal_idle_timeout_seconds: 900,
    monthly_leave_days: 1.0,
  });

  // Live backend states
  const [myStatus, setMyStatus] = useState(null);
  const [myLogs, setMyLogs] = useState({ daily_logs: [], reconciliations: [] });
  const [myCalendar, setMyCalendar] = useState(null);
  const [calLoading, setCalLoading] = useState(false);
  const [announcements, setAnnouncements] = useState([]);
  const [annModalOpen, setAnnModalOpen] = useState(false);
  const [annForm, setAnnForm] = useState({ title: '', content: '', event_date: '', target_department_id: '' });
  const [editingAnn, setEditingAnn] = useState(null);
  const [viewingAnn, setViewingAnn] = useState(null);
  const [selectedCalDay, setSelectedCalDay] = useState(null);
  const [myLeaves, setMyLeaves] = useState({ balances: [], requests: [] });
  const [myOt, setMyOt] = useState({ month_hours: 0, month_limit: 40, year_hours: 0, year_limit: 200, requests: [] });
  const [leaveTypes, setLeaveTypes] = useState([]);

  const [pendingTasks, setPendingTasks] = useState([]);
  const [approvalHistory, setApprovalHistory] = useState([]);
  const [teamCal, setTeamCal] = useState({ days: [], rows: [], present_counts: [], total_members: 0 });
  const [delegations, setDelegations] = useState([]);
  const [explanations, setExplanations] = useState([]);
  const [pendingOtList, setPendingOtList] = useState([]);

  const [employees, setEmployees] = useState([]);
  const [departments, setDepartments] = useState([]);
  const [shifts, setShifts] = useState([]);
  const [holidays, setHolidays] = useState([]);
  const [periods, setPeriods] = useState([]);
  const [selectedPeriodCode, setSelectedPeriodCode] = useState('');
  const [periodSummary, setPeriodSummary] = useState(null);
  const [adjustments, setAdjustments] = useState([]);
  const [dashboardRows, setDashboardRows] = useState([]);
  const [hrSummary, setHrSummary] = useState(null);
  const [pendingZalo, setPendingZalo] = useState([]);
  const [strangerAlerts, setStrangerAlerts] = useState([]);
  const [kiosks, setKiosks] = useState([]);
  const [auditLogs, setAuditLogs] = useState([]);
  const [policies, setPolicies] = useState([]);
  const [aiModelStatus, setAiModelStatus] = useState(null);

  // UI controls
  const [toasts, setToasts] = useState([]);
  const [notifOpen, setNotifOpen] = useState(false);
  const notifRef = useRef(null);

  useEffect(() => {
    setNotifOpen(false);
  }, [activeNav]);

  useEffect(() => {
    if (!notifOpen) return;
    const handleOutside = (e) => {
      if (notifRef.current && !notifRef.current.contains(e.target)) {
        setNotifOpen(false);
      }
    };
    const handleEsc = (e) => {
      if (e.key === 'Escape') setNotifOpen(false);
    };
    document.addEventListener('mousedown', handleOutside);
    document.addEventListener('touchstart', handleOutside);
    document.addEventListener('keydown', handleEsc);
    return () => {
      document.removeEventListener('mousedown', handleOutside);
      document.removeEventListener('touchstart', handleOutside);
      document.removeEventListener('keydown', handleEsc);
    };
  }, [notifOpen]);
  const [mgrTab, setMgrTab] = useState('pending');
  const [selectedRequest, setSelectedRequest] = useState(null);
  const [selectedEmployee, setSelectedEmployee] = useState(null);
  const [inspectingStranger, setInspectingStranger] = useState(null);
  const [strangerImgUrl, setStrangerImgUrl] = useState('');
  const [strangerEmpId, setStrangerEmpId] = useState('');
  const [strangerPunchType, setStrangerPunchType] = useState('check_in');
  const [strangerNote, setStrangerNote] = useState('');
  const [strangerBusy, setStrangerBusy] = useState(false);

  useEffect(() => {
    let active = true;
    let objUrl = '';
    setStrangerImgUrl('');
    if (inspectingStranger && inspectingStranger.has_snapshot) {
      apiFetch(`/api/v1/reconciliation/stranger-alerts/${inspectingStranger.id}/snapshot`)
        .then((res) => (res.ok ? res.blob() : null))
        .then((blob) => {
          if (!active || !blob) return;
          objUrl = URL.createObjectURL(blob);
          setStrangerImgUrl(objUrl);
        })
        .catch(() => {});
    }
    return () => {
      active = false;
      if (objUrl) URL.revokeObjectURL(objUrl);
    };
  }, [inspectingStranger]);

  const [leaveDrawerOpen, setLeaveDrawerOpen] = useState(false);
  const [explainDrawerOpen, setExplainDrawerOpen] = useState(false);
  const [otDrawerOpen, setOtDrawerOpen] = useState(false);

  const [rejectModalReq, setRejectModalReq] = useState(null);
  const [rejectReason, setRejectReason] = useState('');
  const [askMoreModalReq, setAskMoreModalReq] = useState(null);
  const [askMoreNote, setAskMoreNote] = useState('');
  const [cancelReqModal, setCancelReqModal] = useState(null);
  const [withdrawModalOpen, setWithdrawModalOpen] = useState(false);
  const [zaloTokenBox, setZaloTokenBox] = useState(null);

  const [addEmpOpen, setAddEmpOpen] = useState(false);
  const [deptBalOpen, setDeptBalOpen] = useState(false);
  const [manualPunchEmp, setManualPunchEmp] = useState(null);

  // Forms
  const tomorrowIso = new Date(Date.now() + 86400000).toISOString().slice(0, 10);
  const [leaveForm, setLeaveForm] = useState({
    employee_id: '',
    type: 'AL',
    day_part: 'full',
    fromDate: tomorrowIso,
    toDate: tomorrowIso,
    days: 1.0,
    handover: '',
    reason: '',
    is_urgent: false,
    doc_reference: '',
  });
  const [explainForm, setExplainForm] = useState({
    work_date: new Date().toISOString().slice(0, 10),
    reason_type: 'Quên quét',
    proposed_out_time: '17:35',
    note: '',
  });
  const [otForm, setOtForm] = useState({
    work_date: tomorrowIso,
    hours: 2,
    reason: '',
    agreed: true,
  });
  const [delForm, setDelForm] = useState({
    delegatee_id: '',
    valid_from: new Date().toISOString().slice(0, 10),
    valid_to: new Date(Date.now() + 3 * 86400000).toISOString().slice(0, 10),
  });
  const [neForm, setNeForm] = useState({ employee_code: '', full_name: '', role_title: '', password: '', department_id: '', manager_id: '', role: 'employee' });
  const [deptForm, setDeptForm] = useState({ code: '', name: '' });
  const [editingDept, setEditingDept] = useState(null);
  const [selectedDeptForMembers, setSelectedDeptForMembers] = useState('');
  const [deptMembers, setDeptMembers] = useState([]);
  const [newMemberEmpId, setNewMemberEmpId] = useState('');
  const [deptModalTab, setDeptModalTab] = useState('departments');
  const [editingEmpProfile, setEditingEmpProfile] = useState(null);
  const [balForm, setBalForm] = useState({ employee_id: '', leave_type_code: 'AL', year: new Date().getFullYear(), month: new Date().getMonth() + 1, total_days: 1 });
  const [manForm, setManForm] = useState({ work_date: new Date().toISOString().slice(0, 10), shift_id: '', punch_type: 'check_out', time: '17:30', reason: '' });

  const addToast = useCallback((message, type = 'info') => {
    const id = Date.now() + Math.random();
    setToasts((prev) => [...prev, { id, message, type }]);
    setTimeout(() => setToasts((prev) => prev.filter((t) => t.id !== id)), 3800);
  }, []);

  const logout = useCallback(() => {
    setToken('');
    setUser(null);
  }, []);

  useEffect(() => {
    fetch('/api/v1/auth/client-config')
      .then((r) => (r.ok ? r.json() : null))
      .then((cfg) => cfg && setClientCfg((p) => ({ ...p, ...cfg })))
      .catch(() => {});
    const onUnauth = () => setUser(null);
    window.addEventListener('gst-unauthorized', onUnauth);
    return () => window.removeEventListener('gst-unauthorized', onUnauth);
  }, []);

  // Idle timeout auto-logout per Quy chế
  useEffect(() => {
    if (!user) return undefined;
    let lastAct = Date.now();
    const touch = () => { lastAct = Date.now(); };
    const evts = ['pointerdown', 'keydown', 'mousemove', 'input'];
    evts.forEach((e) => window.addEventListener(e, touch, { passive: true }));
    const timer = setInterval(() => {
      if ((Date.now() - lastAct) / 1000 >= (clientCfg.portal_idle_timeout_seconds || 900)) {
        logout();
        setLoginErr('Phiên đăng nhập tự động đăng xuất do không có thao tác.');
      }
    }, 5000);
    return () => {
      evts.forEach((e) => window.removeEventListener(e, touch));
      clearInterval(timer);
    };
  }, [user, clientCfg.portal_idle_timeout_seconds, logout]);

  const loadMyCalendar = useCallback(async (year, month) => {
    setCalLoading(true);
    try {
      const qs = year && month ? `?year=${year}&month=${month}` : '';
      const cal = await apiJson(`/api/v1/attendance/my-calendar${qs}`);
      setMyCalendar(cal);
    } catch (err) {
      addToast(err.message, 'error');
    } finally {
      setCalLoading(false);
    }
  }, [addToast]);

  const shiftCalendarMonth = useCallback(
    (delta) => {
      const now = new Date();
      const curY = myCalendar?.year || now.getFullYear();
      const curM = myCalendar?.month || now.getMonth() + 1;
      const d = new Date(curY, curM - 1 + delta, 1);
      loadMyCalendar(d.getFullYear(), d.getMonth() + 1);
    },
    [myCalendar, loadMyCalendar]
  );

  const loadAnnouncements = useCallback(async () => {
    try {
      const list = await apiJson('/api/v1/hr-setup/announcements');
      setAnnouncements(list || []);
    } catch {
      // ignore
    }
  }, []);

  const loadSelfData = useCallback(async () => {
    try {
      const [st, logs, cal, lv, ot, lts, anns] = await Promise.all([
        apiJson('/api/v1/onboarding/me/status'),
        apiJson('/api/v1/attendance/my-logs'),
        apiJson('/api/v1/attendance/my-calendar'),
        apiJson('/api/v1/leaves/my'),
        apiJson('/api/v1/attendance/overtime/my'),
        apiJson('/api/v1/hr-setup/leave-types'),
        apiJson('/api/v1/hr-setup/announcements').catch(() => []),
      ]);
      setMyStatus(st);
      setMyLogs(logs);
      setMyCalendar(cal);
      setMyLeaves(lv);
      setMyOt(ot);
      setLeaveTypes(lts);
      setAnnouncements(anns || []);
      if (cal.missing_alert) {
        setExplainForm((f) => ({ ...f, work_date: cal.missing_alert.work_date }));
      }
    } catch (err) {
      addToast(err.message, 'error');
    }
  }, [addToast]);

  const loadManagerData = useCallback(async () => {
    try {
      const [tasks, hist, team, dels, exps, ots] = await Promise.all([
        apiJson('/api/v1/leaves/pending-tasks'),
        apiJson('/api/v1/leaves/approval-history'),
        apiJson('/api/v1/leaves/team-calendar'),
        apiJson('/api/v1/hr-setup/delegations'),
        apiJson('/api/v1/attendance/explanations'),
        apiJson('/api/v1/attendance/overtime/pending'),
      ]);
      setPendingTasks(tasks);
      setApprovalHistory(hist);
      setTeamCal(team);
      setDelegations(dels);
      setExplanations(exps);
      setPendingOtList(ots);
    } catch (err) {
      addToast(err.message, 'error');
    }
  }, [addToast]);

  const loadHrAndAdminData = useCallback(
    async (me) => {
      const meObj = typeof me === 'string' ? { role: me, roles: [me] } : me;
      try {
        const isHrOrDir = hasRole(meObj, 'hr', 'director');
        const isAdminOnly = hasRole(meObj, 'admin');

        const [emps, depts, shs, hols, pers] = await Promise.all([
          apiJson('/api/v1/hr-setup/employees'),
          apiJson('/api/v1/hr-setup/departments'),
          apiJson('/api/v1/hr-setup/shifts'),
          apiJson('/api/v1/hr-setup/holidays'),
          apiJson('/api/v1/hr-setup/payroll-periods'),
        ]);
        setEmployees(emps);
        setDepartments(depts);
        setShifts(shs);
        setHolidays(hols);
        setPeriods(pers);
        if (pers.length) {
          const openP = pers.find((p) => p.status === 'open') || pers[0];
          setSelectedPeriodCode((prev) => prev || openP.period_code);
        }
        if (depts.length) {
          setNeForm((f) => (f.department_id ? f : { ...f, department_id: depts[0].id }));
          setSelectedDeptForMembers((prev) => prev || depts[0].id);
        }
        if (shs.length) {
          setManForm((f) => (f.shift_id ? f : { ...f, shift_id: shs[0].id }));
        }

        if (isHrOrDir) {
          const isRealHr = hasRole(meObj, 'hr');
          const [adjs, dash, sum, zalo, strangers, pols] = await Promise.all([
            apiJson('/api/v1/reconciliation/adjustments'),
            apiJson('/api/v1/reconciliation/dashboard'),
            apiJson('/api/v1/reconciliation/hr-summary'),
            isRealHr ? apiJson('/api/v1/onboarding/zalo-links/pending') : Promise.resolve([]),
            apiJson('/api/v1/reconciliation/stranger-alerts'),
            apiJson('/api/v1/hr-setup/policies').catch(() => []),
          ]);
          setAdjustments(adjs);
          setDashboardRows(dash);
          setHrSummary(sum);
          setPendingZalo(zalo);
          setStrangerAlerts(strangers);
          setPolicies(pols);
        }

        if (isAdminOnly) {
          const [devs, pols, aiSt] = await Promise.all([
            apiJson('/api/v1/attendance/devices'),
            apiJson('/api/v1/hr-setup/policies'),
            apiJson('/api/v1/hr-setup/ai-model-status').catch(() => null),
          ]);
          setKiosks(devs);
          setPolicies(pols);
          setAiModelStatus(aiSt);
        }

        if (hasRole(meObj, 'hr', 'director', 'admin')) {
          const logs = await apiJson('/api/v1/reconciliation/audit-logs');
          setAuditLogs(logs);
        }
      } catch (err) {
        addToast(err.message, 'error');
      }
    },
    [addToast]
  );

  const loadPeriodSummary = useCallback(async (code) => {
    if (!code) return;
    try {
      const data = await apiJson(`/api/v1/reconciliation/periods/${encodeURIComponent(code)}/summary`);
      setPeriodSummary(data);
    } catch {
      // ignore
    }
  }, []);

  useEffect(() => {
    if (selectedPeriodCode && user && hasRole(user, 'hr', 'director', 'manager')) {
      loadPeriodSummary(selectedPeriodCode);
    }
  }, [selectedPeriodCode, user, loadPeriodSummary]);

  const loadDeptMembers = useCallback(async (deptId) => {
    if (!deptId) return;
    try {
      const list = await apiJson(`/api/v1/hr-setup/departments/${deptId}/members`);
      setDeptMembers(list || []);
    } catch {
      // ignore
    }
  }, []);

  useEffect(() => {
    if (selectedDeptForMembers && deptBalOpen) {
      loadDeptMembers(selectedDeptForMembers);
    }
  }, [selectedDeptForMembers, deptBalOpen, loadDeptMembers]);

  const loadAllForUser = useCallback(
    async (me) => {
      if (!me.is_system_account) {
        await loadSelfData();
      } else {
        await loadAnnouncements();
      }
      if (hasRole(me, 'manager', 'hr', 'director')) {
        try {
          const empList = await apiJson('/api/v1/hr-setup/employees');
          setEmployees(empList);
        } catch {
          // ignore
        }
        await loadManagerData();
      }
      if (hasRole(me, 'hr', 'director', 'admin')) {
        await loadHrAndAdminData(me);
      }
    },
    [loadSelfData, loadAnnouncements, loadManagerData, loadHrAndAdminData]
  );

  const pickLandingNav = (me) => {
    if (hasRole(me, 'hr')) return 'hr_dashboard';
    if (hasRole(me, 'admin')) return 'admin_config';
    if (hasRole(me, 'director', 'manager')) return 'mgr_approvals';
    return 'my_overview';
  };

  const didBootRef = useRef(false);
  useEffect(() => {
    if (didBootRef.current) return;
    didBootRef.current = true;
    const tok = getToken();
    if (!tok) {
      setBooting(false);
      return;
    }
    apiJson('/api/v1/auth/me')
      .then(async (me) => {
        setUser(me);
        setActiveNav(pickLandingNav(me));
        await loadAllForUser(me);
      })
      .catch(() => setToken(''))
      .finally(() => setBooting(false));
  }, [loadAllForUser]);

  const handleLogin = async (e) => {
    e.preventDefault();
    setLoginErr('');
    try {
      const data = await apiJson('/api/v1/auth/login', {
        method: 'POST',
        body: JSON.stringify({ employee_code: loginCode.trim(), password: loginPass }),
      });
      setToken(data.access_token);
      const me = await apiJson('/api/v1/auth/me');
      setUser(me);
      setActiveNav(pickLandingNav(me));
      await loadAllForUser(me);
    } catch (err) {
      setLoginErr(err.message || 'Đăng nhập thất bại');
    }
  };

  // Actions
  const handleCreateLeave = async () => {
    const startT = leaveForm.day_part === 'afternoon' ? clientCfg.default_afternoon_start : clientCfg.default_shift_start;
    const endT = leaveForm.day_part === 'morning' ? clientCfg.default_morning_end : clientCfg.default_shift_end;
    try {
      const payload = {
        leave_type_code: leaveForm.type,
        start_at: `${leaveForm.fromDate}T${startT}:00+07:00`,
        end_at: `${leaveForm.toDate}T${endT}:00+07:00`,
        day_part: leaveForm.day_part,
        total_days: Number(leaveForm.days),
        reason: leaveForm.reason || undefined,
        is_urgent: leaveForm.is_urgent,
        doc_reference: leaveForm.doc_reference || undefined,
        handover_to: leaveForm.handover || undefined,
        ...(leaveForm.employee_id ? { employee_id: leaveForm.employee_id } : {}),
      };
      const res = await apiJson('/api/v1/leaves', { method: 'POST', body: JSON.stringify(payload) });
      addToast(`Đã gửi đơn ${res.request_code} (${LEAVE_STATUS_VI[res.status] || res.status}).`, 'success');
      setLeaveDrawerOpen(false);
      setLeaveForm((f) => ({ ...f, reason: '', doc_reference: '', employee_id: '' }));
      await loadAllForUser(user);
    } catch (err) {
      addToast(err.message, 'error');
    }
  };

  const handleSubmitExplain = async () => {
    try {
      await apiJson('/api/v1/attendance/explain', { method: 'POST', body: JSON.stringify(explainForm) });
      setExplainDrawerOpen(false);
      addToast('Đã gửi giải trình chấm công cho Quản lý và HR.', 'success');
      await loadAllForUser(user);
    } catch (err) {
      addToast(err.message, 'error');
    }
  };

  const handleSubmitOt = async () => {
    try {
      await apiJson('/api/v1/attendance/overtime', { method: 'POST', body: JSON.stringify(otForm) });
      setOtDrawerOpen(false);
      addToast(`Đã gửi đề nghị làm thêm ${otForm.hours} giờ.`, 'success');
      await loadAllForUser(user);
    } catch (err) {
      addToast(err.message, 'error');
    }
  };

  const handleCancelLeave = async (req) => {
    try {
      await apiJson(`/api/v1/leaves/${req.id}/cancel`, { method: 'POST', body: JSON.stringify({ reason: 'Nhân viên chủ động hủy đơn' }) });
      setCancelReqModal(null);
      addToast(`Đã hủy đơn ${req.request_code} và hoàn quỹ phép.`, 'success');
      await loadAllForUser(user);
    } catch (err) {
      addToast(err.message, 'error');
    }
  };

  const handleApproveLeave = async (reqId, code) => {
    try {
      const res = await apiJson(`/api/v1/leaves/${reqId}/act`, { method: 'POST', body: JSON.stringify({ approve: true, reason: 'Đồng ý phê duyệt' }) });
      setSelectedRequest(null);
      addToast(res.status === 'pending_approval' ? `Đã duyệt cấp 1 đơn ${code}, chuyển lên cấp 2.` : `Đã phê duyệt hoàn tất đơn ${code}.`, 'success');
      await loadAllForUser(user);
    } catch (err) {
      addToast(err.message, 'error');
    }
  };

  const handleConfirmReject = async () => {
    if (!rejectReason.trim()) return addToast('Bắt buộc nhập lý do từ chối.', 'warning');
    try {
      const targetId = rejectModalReq.leave_request_id || rejectModalReq.id;
      await apiJson(`/api/v1/leaves/${targetId}/act`, { method: 'POST', body: JSON.stringify({ approve: false, reason: rejectReason.trim() }) });
      addToast(`Đã từ chối đơn ${rejectModalReq.request_code} và hoàn quỹ phép.`, 'info');
      setRejectModalReq(null);
      setRejectReason('');
      setSelectedRequest(null);
      await loadAllForUser(user);
    } catch (err) {
      addToast(err.message, 'error');
    }
  };

  const handleConfirmAskMore = async () => {
    if (!askMoreNote.trim()) return addToast('Nhập nội dung cần nhân viên làm rõ.', 'warning');
    try {
      const targetId = askMoreModalReq.leave_request_id || askMoreModalReq.id;
      await apiJson(`/api/v1/leaves/${targetId}/ask-more`, { method: 'POST', body: JSON.stringify({ note: askMoreNote.trim() }) });
      addToast(`Đã gửi yêu cầu làm rõ đơn ${askMoreModalReq.request_code}. Đồng hồ SLA đã tạm dừng.`, 'info');
      setAskMoreModalReq(null);
      setAskMoreNote('');
      setSelectedRequest(null);
      await loadAllForUser(user);
    } catch (err) {
      addToast(err.message, 'error');
    }
  };

  const explainableIssues = useMemo(() => {
    if (!myCalendar || myCalendar.exempt_attendance) return [];
    const map = new Map();
    if (myCalendar.missing_alert?.work_date) {
      map.set(myCalendar.missing_alert.work_date, {
        work_date: myCalendar.missing_alert.work_date,
        label: myCalendar.missing_alert.first_in ? `Thiếu lượt ra (Vào ${myCalendar.missing_alert.first_in})` : 'Thiếu lượt chấm công',
      });
    }
    const statusLabels = { missing: 'Thiếu lượt', late: 'Đi muộn / Về sớm', absent: 'Vắng không phép' };
    (myCalendar.days || []).forEach((d) => {
      if (['missing', 'late', 'absent'].includes(d.status) && !map.has(d.date)) {
        map.set(d.date, {
          work_date: d.date,
          label: statusLabels[d.status] || 'Bất thường chấm công',
        });
      }
    });
    return Array.from(map.values()).sort((a, b) => b.work_date.localeCompare(a.work_date));
  }, [myCalendar]);

  const hasExplainableIssue = explainableIssues.length > 0;

  const openExplainForDate = (workDate) => {
    const target = workDate || explainableIssues[0]?.work_date;
    if (!target) return;
    setExplainForm((f) => ({ ...f, work_date: target }));
    setExplainDrawerOpen(true);
  };

  const pendingNewEmployeesForMe = useMemo(() => {
    if (!user) return [];
    const pending = employees.filter((e) => e.status === 'pending_hr');
    if (hasRole(user, 'hr', 'director')) return pending;
    if (hasRole(user, 'manager')) {
      return pending.filter(
        (e) => (user.department_id && e.department_id === user.department_id) || e.manager_id === user.id
      );
    }
    return [];
  }, [employees, user]);

  const handleApproveNewEmployee = async (e) => {
    const days = prompt(
      `Duyệt ${e.full_name} (${e.employee_code}${e.dept_name ? ` · ${e.dept_name}` : ''}) vào làm & cấp số phép tháng này:`,
      String(clientCfg.monthly_leave_days || 1)
    );
    if (days === null) return;
    try {
      await apiJson(`/api/v1/hr-setup/employees/${e.id}/approve`, {
        method: 'POST',
        body: JSON.stringify({ monthly_leave_days: days }),
      });
      addToast(`Đã duyệt ${e.employee_code} vào làm.`, 'success');
      await loadAllForUser(user);
    } catch (err) {
      addToast(err.message, 'error');
    }
  };

  const navGroups = useMemo(() => {
    if (!user) return [];
    const myPending = myLeaves.requests.filter((r) => r.status === 'pending_approval').length;
    const groups = [];
    if (!user.is_system_account) {
      groups.push({
        title: 'Cá nhân',
        items: [
          { id: 'my_overview', label: 'Tổng quan', icon: LayoutDashboard },
          { id: 'my_requests', label: 'Đơn từ', icon: FileText, badge: myPending },
          { id: 'my_privacy', label: 'Quyền riêng tư', icon: ShieldCheck },
        ],
      });
    }
    if (hasRole(user, 'manager', 'hr', 'director')) {
      groups.push({
        title: 'Đội nhóm',
        items: [
          {
            id: 'mgr_approvals',
            label: 'Phê duyệt',
            icon: CheckSquare,
            badge: pendingTasks.length + pendingNewEmployeesForMe.length + (hasRole(user, 'hr') ? pendingZalo.length : 0),
          },
          { id: 'mgr_team', label: 'Lịch nhóm', icon: CalendarDays },
        ],
      });
    }
    if (hasRole(user, 'hr', 'director')) {
      groups.push({
        title: 'Nhân sự',
        items: [
          { id: 'hr_dashboard', label: 'Bảng điều khiển', icon: Building2 },
          { id: 'hr_employees', label: 'Nhân viên', icon: Users },
          { id: 'hr_payroll', label: 'Kỳ công', icon: Lock },
        ],
      });
    }
    if (hasRole(user, 'hr', 'director', 'admin')) {
      const offlineKiosks = kiosks.filter((k) => k.status !== 'online').length;
      const sysItems = [
        { id: 'admin_config', label: 'Thiết lập', icon: Sliders },
      ];
      if (hasRole(user, 'admin')) {
        sysItems.push({ id: 'admin_kiosks', label: 'Thiết bị', icon: MonitorSmartphone, badge: offlineKiosks, badgeDanger: offlineKiosks > 0 });
      }
      sysItems.push({ id: 'admin_audit', label: 'Nhật ký', icon: History });
      groups.push({ title: 'Hệ thống', items: sysItems });
    }
    return groups;
  }, [user, myLeaves.requests, pendingTasks.length, kiosks]);

  const notifItems = useMemo(() => {
    if (!user) return [];
    const items = [];
    const isMgrRole = hasRole(user, 'manager', 'hr', 'director');
    const isHrRole = hasRole(user, 'hr', 'director');

    if (isMgrRole) {
      pendingTasks.forEach((t) => {
        items.push({
          id: `task-${t.task_id}`,
          title: `${t.request_code} · ${t.employee_name}`,
          subtitle: `${t.leave_type_name} · ${t.sla_paused ? 'Đang hỏi thêm' : `Còn ${t.sla_hours_left}g SLA`}`,
          onClick: () => {
            setActiveNav('mgr_approvals');
            setMgrTab('pending');
            setSelectedRequest(t);
            setNotifOpen(false);
          },
        });
      });
      explanations
        .filter((x) => x.status === 'pending')
        .forEach((ex) => {
          items.push({
            id: `exp-${ex.id}`,
            title: `Giải trình · ${ex.employee_name}`,
            subtitle: `${formatDateVn(ex.work_date)} · ${ex.reason_type}`,
            onClick: () => {
              setActiveNav('mgr_approvals');
              setMgrTab('pending');
              setNotifOpen(false);
            },
          });
        });
      pendingOtList.forEach((ot) => {
        items.push({
          id: `ot-${ot.id}`,
          title: `Đăng ký OT · ${ot.employee_name}`,
          subtitle: `${formatDateVn(ot.work_date)} · ${ot.hours} giờ`,
          onClick: () => {
            setActiveNav('mgr_approvals');
            setMgrTab('pending');
            setNotifOpen(false);
          },
        });
      });
    }

    pendingNewEmployeesForMe.forEach((e) => {
      items.push({
        id: `newemp-${e.id}`,
        title: `Nhân viên mới · ${e.full_name}`,
        subtitle: `${e.employee_code}${e.dept_name ? ` · ${e.dept_name}` : ''} · Chờ duyệt`,
        onClick: () => {
          setActiveNav(hasRole(user, 'hr', 'director') ? 'hr_dashboard' : 'mgr_approvals');
          setMgrTab('pending');
          setNotifOpen(false);
        },
      });
    });

    if (isHrRole) {
      pendingZalo.forEach((z) => {
        items.push({
          id: `zalo-${z.id}`,
          title: `Liên kết Zalo · ${z.employee_name}`,
          subtitle: `${z.employee_code} · Chờ HR xác nhận`,
          onClick: () => {
            setActiveNav('hr_dashboard');
            setNotifOpen(false);
          },
        });
      });
      strangerAlerts
        .filter((a) => !a.resolved_status)
        .forEach((a) => {
          items.push({
            id: `stranger-${a.id}`,
            title: `Cảnh báo Camera · ${a.reason}`,
            subtitle: formatDateTimeVn(a.captured_at),
            onClick: () => {
              setActiveNav('hr_dashboard');
              setNotifOpen(false);
            },
          });
        });
    }

    if (hasRole(user, 'admin')) {
      kiosks
        .filter((k) => k.status !== 'online')
        .forEach((k) => {
          items.push({
            id: `kiosk-${k.id}`,
            title: `Kiosk ngoại tuyến · ${k.name}`,
            subtitle: `${k.device_code}${k.offline_minutes ? ` · ${k.offline_minutes}p` : ''}`,
            onClick: () => {
              setActiveNav('admin_kiosks');
              setNotifOpen(false);
            },
          });
        });
    }

    myLeaves.requests.forEach((r) => {
      if (r.sla_paused) {
        items.push({
          id: `my-clarify-${r.id}`,
          title: `Cần làm rõ · ${r.request_code}`,
          subtitle: r.clarification_note || r.leave_type_name,
          onClick: () => {
            setActiveNav('my_requests');
            setSelectedRequest(r);
            setNotifOpen(false);
          },
        });
      } else if (r.status === 'pending_employee_confirm' || r.status === 'pending_unpaid_confirm') {
        items.push({
          id: `my-confirm-${r.id}`,
          title: `Cần xác nhận · ${r.request_code}`,
          subtitle: LEAVE_STATUS_VI[r.status] || r.leave_type_name,
          onClick: () => {
            setActiveNav('my_requests');
            setSelectedRequest(r);
            setNotifOpen(false);
          },
        });
      } else if (r.doc_status === 'pending_doc' || r.doc_status === 'overdue') {
        items.push({
          id: `my-doc-${r.id}`,
          title: `Cần nộp chứng từ · ${r.request_code}`,
          subtitle: `${r.leave_type_name} · ${formatDateVn(r.start_at)}`,
          onClick: () => {
            setActiveNav('my_requests');
            setSelectedRequest(r);
            setNotifOpen(false);
          },
        });
      }
    });

    if (myCalendar?.missing_alert) {
      items.push({
        id: `missing-${myCalendar.missing_alert.work_date}`,
        title: 'Thiếu lượt chấm công',
        subtitle: `Ngày ${formatDateVn(myCalendar.missing_alert.work_date)} · Bấm để giải trình`,
        onClick: () => {
          setActiveNav('my_overview');
          setExplainForm((f) => ({ ...f, work_date: myCalendar.missing_alert.work_date }));
          setExplainDrawerOpen(true);
          setNotifOpen(false);
        },
      });
    }

    (myCalendar?.upcoming_holidays || []).forEach((h) => {
      items.push({
        id: `hol-${h.id}`,
        title: `Lịch nghỉ lễ · ${h.name}`,
        subtitle: `Ngày ${formatDateVn(h.date)} · ${h.is_paid ? 'Hưởng nguyên lương' : 'Không hưởng lương'}`,
        onClick: () => {
          setActiveNav('my_overview');
          loadMyCalendar(h.year, h.month);
          setNotifOpen(false);
        },
      });
    });

    (announcements || []).slice(0, 10).forEach((a) => {
      const roleVi = ROLE_LABELS_VI[a.created_by_role] || 'Quản lý';
      items.push({
        id: `ann-${a.id}`,
        title: `Thông báo · ${a.title}`,
        subtitle: `${a.created_by_name} (${roleVi}) · ${a.target_department_name}${a.event_date ? ` · ${formatDateVn(a.event_date)}` : ''}`,
        onClick: () => {
          setViewingAnn(a);
          setNotifOpen(false);
        },
      });
    });

    return items;
  }, [user, pendingTasks, explanations, pendingOtList, pendingZalo, employees, strangerAlerts, kiosks, myLeaves.requests, myCalendar, loadMyCalendar, announcements]);

  if (kioskMode) {
    return (
      <>
        <KioskScreen onExit={() => setKioskMode(false)} addToast={addToast} />
      <ToastContainer toasts={toasts} onDismiss={(id) => setToasts((p) => p.filter((x) => x.id !== id))} />
      </>
    );
  }

  if (booting) {
    return <div className="min-h-screen flex items-center justify-center text-sm text-slate-500">Đang tải GST Workforce...</div>;
  }

  if (!user) {
    return (
      <div className="min-h-screen bg-slate-50 flex flex-col items-center justify-center p-4">
        <div className="w-full max-w-md bg-white rounded-2xl border border-slate-200 shadow-lg p-7 space-y-5">
          <div className="flex items-center gap-2.5">
            <div className="w-9 h-9 rounded-xl bg-orange-600 text-white font-bold text-xs flex items-center justify-center">GST</div>
            <div>
              <div className="text-base font-semibold text-slate-900">GST Workforce</div>
              <div className="text-xs text-slate-500">Cổng Chấm Công &amp; Nghỉ Phép</div>
            </div>
          </div>
          <form onSubmit={handleLogin} className="space-y-4">
            <div>
              <label className="block text-xs font-medium text-slate-700 mb-1">Mã nhân viên</label>
              <input
                required
                value={loginCode}
                onChange={(e) => setLoginCode(e.target.value)}
                placeholder="VD: GD001, QL001, NS001, QT001, NV001"
                className="w-full px-3.5 py-2.5 border border-slate-300 rounded-xl text-sm focus:outline-none focus:border-orange-500"
              />
            </div>
            <div>
              <label className="block text-xs font-medium text-slate-700 mb-1">Mật khẩu</label>
              <input
                type="password"
                required
                value={loginPass}
                onChange={(e) => setLoginPass(e.target.value)}
                placeholder="Nhập mật khẩu..."
                className="w-full px-3.5 py-2.5 border border-slate-300 rounded-xl text-sm focus:outline-none focus:border-orange-500"
              />
            </div>
            {loginErr && <div className="text-xs text-red-600 font-medium">{loginErr}</div>}
            <button
              type="submit"
              className="w-full py-2.5 rounded-xl bg-orange-600 hover:bg-orange-700 text-white text-sm font-semibold shadow-sm transition-colors"
            >
              Đăng nhập
            </button>
          </form>
        </div>
      <ToastContainer toasts={toasts} onDismiss={(id) => setToasts((p) => p.filter((x) => x.id !== id))} />
      </div>
    );
  }

  const alBal = myLeaves.balances.find((b) => b.leave_type_code === 'AL') || myLeaves.balances[0];
  const meBalAvail = alBal ? Number(alBal.available_days) : 0;
  const meBalTotal = alBal ? Number(alBal.total_days) : 0;
  const meBalUsed = alBal ? Number(alBal.used_days) : 0;
  const meBalHeld = alBal ? Number(alBal.held_days) : 0;
  const latestScan = myLogs.daily_logs?.[0];
  const latestRec = myLogs.reconciliations?.[0];

  const renderMyOverview = () => (
    <div className="space-y-6">
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <h1 className="text-xl font-semibold text-slate-900">Tổng quan cá nhân</h1>
        <div className="flex flex-wrap items-center gap-2">
          {myStatus?.attendance_mode === 'alternative_pin' && !myCalendar?.exempt_attendance && (
            <button
              onClick={async () => {
                try {
                  const r = await apiJson('/api/v1/attendance/alternative-checkin', { method: 'POST', body: JSON.stringify({ note: 'Chấm công cổng nội bộ' }) });
                  addToast(`Đã chấm công cổng nội bộ lúc ${formatDateTimeVn(r.scan_time)}.`, 'success');
                  await loadSelfData();
                } catch (err) {
                  addToast(err.message, 'error');
                }
              }}
              className="inline-flex items-center gap-1.5 px-3 py-2 rounded-lg bg-slate-900 text-xs font-medium text-white hover:bg-slate-800"
            >
              Chấm công nội bộ
            </button>
          )}
          {!myCalendar?.exempt_attendance && (
            <>
              {hasExplainableIssue && (
                <button
                  onClick={() => openExplainForDate()}
                  className="inline-flex items-center gap-1.5 px-3 py-2 rounded-lg border border-amber-300 bg-amber-50 text-xs font-medium text-amber-800 hover:bg-amber-100"
                >
                  <AlertTriangle className="w-3.5 h-3.5 text-amber-600" />
                  Giải trình ({explainableIssues.length})
                </button>
              )}
              <button
                onClick={() => setOtDrawerOpen(true)}
                className="inline-flex items-center gap-1.5 px-3 py-2 rounded-lg border border-slate-300 bg-white text-xs font-medium text-slate-700 hover:bg-slate-50"
              >
                <Clock className="w-3.5 h-3.5 text-slate-500" />
                Đăng ký OT
              </button>
            </>
          )}
          <button
            onClick={() => setLeaveDrawerOpen(true)}
            className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg bg-orange-600 text-xs font-medium text-white hover:bg-orange-700 shadow-xs"
          >
            <Plus className="w-3.5 h-3.5" />
            {hasRole(user, 'director') ? 'Tạo lịch vắng' : 'Tạo đơn nghỉ'}
          </button>
        </div>
      </div>

      {myCalendar?.missing_alert && (
        <div className="bg-amber-50 border border-amber-200 rounded-xl px-4 py-3 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
          <div className="flex items-center gap-2.5 text-xs">
            <AlertTriangle className="w-4 h-4 text-amber-600 shrink-0" />
            <span className="font-semibold text-amber-950">Thiếu lượt ngày {formatDateVn(myCalendar.missing_alert.work_date)}</span>
            <span className="text-amber-800">
              {myCalendar.missing_alert.first_in ? `Vào ca ${myCalendar.missing_alert.first_in}` : 'Chưa có lượt quét'} · Cần giải trình
            </span>
          </div>
          <button
            onClick={() => setExplainDrawerOpen(true)}
            className="shrink-0 px-3 py-1.5 rounded-lg bg-amber-600 text-white text-xs font-medium hover:bg-amber-700"
          >
            Giải trình ngay
          </button>
        </div>
      )}

      <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
        <div className="bg-white rounded-xl border border-slate-200 p-5 shadow-xs">
          <div className="flex items-center justify-between">
            <span className="text-xs font-medium text-slate-500">Chấm công gần nhất</span>
            <StatusBadge
              status={myCalendar?.exempt_attendance ? 'approved' : latestRec ? latestRec.status : latestScan ? 'on_time' : 'neutral'}
              text={myCalendar?.exempt_attendance ? 'Miễn chấm công' : latestRec ? (RECON_STATUS_VI[latestRec.status] || latestRec.status) : latestScan ? 'Đã ghi nhận' : 'Chưa có log'}
            />
          </div>
          <div className="mt-2.5 flex items-baseline gap-2">
            <span className="text-3xl font-semibold text-slate-900 tabular-nums">
              {latestScan ? new Date(latestScan.first_scan_time).toTimeString().slice(0, 5) : '—'}
            </span>
            <span className="text-xs text-slate-500">{latestScan?.device_name || 'Kiosk'}</span>
          </div>
          <div className="mt-4 text-xs text-slate-500 border-t border-slate-100 pt-3">
            {latestRec?.explanation_text || (latestScan ? `Ngày ${formatDateVn(latestScan.work_date)}` : 'Hãy quét mặt tại Kiosk khi vào/ra ca')}
          </div>
        </div>

        <div className="bg-white rounded-xl border border-slate-200 p-5 shadow-xs">
          <div className="flex items-center justify-between">
            <span className="text-xs font-medium text-slate-500">Phép năm tháng hiện tại</span>
            <span className="text-xs text-slate-400 tabular-nums">Hạn tồn 31/03</span>
          </div>
          <div className="mt-2.5 flex items-baseline gap-2">
            <span className="text-3xl font-semibold text-slate-900 tabular-nums">
              {Number((meBalAvail * 2).toFixed(1)).toString().replace('.', ',')}
            </span>
            <span className="text-sm text-slate-500">
              / {Number((meBalTotal * 2).toFixed(1)).toString().replace('.', ',')} buổi
            </span>
          </div>
          <div className="mt-4 text-xs text-slate-500 flex items-center justify-between border-t border-slate-100 pt-3 tabular-nums">
            <span>Đã dùng: <strong className="text-slate-800">{Number((meBalUsed * 2).toFixed(1)).toString().replace('.', ',')} buổi</strong></span>
            <span>Tạm giữ: <strong className="text-amber-600">{Number((meBalHeld * 2).toFixed(1)).toString().replace('.', ',')} buổi</strong></span>
          </div>
        </div>

        <div className="bg-white rounded-xl border border-slate-200 p-5 shadow-xs">
          <div className="flex items-center justify-between">
            <span className="text-xs font-medium text-slate-500">Làm thêm giờ (OT)</span>
            <span className="text-xs font-medium text-amber-600 tabular-nums">Còn {(myOt.month_limit - myOt.month_hours).toFixed(1)}g</span>
          </div>
          <div className="mt-2.5 flex items-baseline gap-2">
            <span className="text-3xl font-semibold text-slate-900 tabular-nums">{myOt.month_hours}</span>
            <span className="text-sm text-slate-500">/ {myOt.month_limit} giờ tháng</span>
          </div>
          <div className="mt-4">
            <div className="flex justify-between text-xs text-slate-500 mb-1.5 tabular-nums">
              <span>Năm nay: {myOt.year_hours}/{myOt.year_limit}g</span>
              <span>{Math.min(100, Math.round((myOt.month_hours / Math.max(1, myOt.month_limit)) * 100))}%</span>
            </div>
            <div className="h-2 bg-slate-100 rounded-full overflow-hidden">
              <div
                className="h-full bg-amber-500 rounded-full"
                style={{ width: `${Math.min(100, (myOt.month_hours / Math.max(1, myOt.month_limit)) * 100)}%` }}
              />
            </div>
          </div>
        </div>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-12 gap-6">
        <div className="lg:col-span-5 bg-white rounded-xl border border-slate-200 p-5 shadow-xs space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-1.5">
              <button
                type="button"
                onClick={() => shiftCalendarMonth(-1)}
                disabled={calLoading}
                title="Tháng trước"
                className="p-1.5 rounded-lg border border-slate-200 text-slate-600 hover:bg-slate-50 disabled:opacity-50"
              >
                <ChevronLeft className="w-4 h-4" />
              </button>
              <h2 className="text-sm font-semibold text-slate-900 min-w-[110px] text-center tabular-nums">
                Tháng {myCalendar ? `${String(myCalendar.month).padStart(2, '0')}/${myCalendar.year}` : ''}
              </h2>
              <button
                type="button"
                onClick={() => shiftCalendarMonth(1)}
                disabled={calLoading}
                title="Tháng sau"
                className="p-1.5 rounded-lg border border-slate-200 text-slate-600 hover:bg-slate-50 disabled:opacity-50"
              >
                <ChevronRight className="w-4 h-4" />
              </button>
              {myCalendar && (myCalendar.year !== new Date().getFullYear() || myCalendar.month !== new Date().getMonth() + 1) && (
                <button
                  type="button"
                  onClick={() => loadMyCalendar()}
                  disabled={calLoading}
                  className="ml-1 px-2 py-1 rounded-md text-[11px] font-medium text-orange-600 bg-orange-50 hover:bg-orange-100"
                >
                  Tháng này
                </button>
              )}
            </div>
            {myCalendar && (
              <span className="text-xs text-slate-500 tabular-nums">
                {myCalendar.summary.on_time} đủ · {myCalendar.summary.late} muộn · {myCalendar.summary.leave} phép · {myCalendar.summary.missing} thiếu
                {myCalendar.summary.holiday > 0 ? ` · ${myCalendar.summary.holiday} lễ` : ''}
              </span>
            )}
          </div>
          <div className="grid grid-cols-7 gap-1.5 text-center text-[11px] font-medium text-slate-400">
            {['T2', 'T3', 'T4', 'T5', 'T6', 'T7', 'CN'].map((d) => <div key={d}>{d}</div>)}
          </div>
          <div className={`grid grid-cols-7 gap-1.5 text-center text-xs tabular-nums transition-opacity ${calLoading ? 'opacity-50' : ''}`}>
            {myCalendar &&
              Array.from({ length: myCalendar.first_weekday }).map((_, i) => <div key={`emp-${i}`} className="h-8" />)}
            {myCalendar?.cells?.map((cell) => {
              const cls = {
                on_time: 'bg-emerald-50 text-emerald-800 border border-emerald-200/80',
                late: 'bg-amber-50 text-amber-800 border border-amber-300',
                leave: 'bg-blue-50 text-blue-800 border border-blue-200',
                holiday: 'bg-purple-50 text-purple-700 border border-purple-200 font-semibold',
                missing: 'bg-red-50 text-red-700 border border-red-300 font-semibold',
                today: 'bg-orange-600 text-white font-semibold shadow-xs',
                weekend: 'bg-slate-50 text-slate-400',
                future: 'bg-white text-slate-400 border border-slate-100',
              }[cell.status] || 'bg-slate-50 text-slate-500';
              const statusTitle = cell.is_holiday
                ? `${formatDateVn(cell.date)} — ${cell.holiday_name} (${cell.holiday_is_paid ? 'Hưởng nguyên lương' : 'Không hưởng lương'})`
                : {
                    on_time: `${formatDateVn(cell.date)} — Đủ công`,
                    late: `${formatDateVn(cell.date)} — Đi muộn / Về sớm`,
                    leave: `${formatDateVn(cell.date)} — Nghỉ phép / Công tác`,
                    missing: `${formatDateVn(cell.date)} — Thiếu lượt chấm công`,
                    today: `${formatDateVn(cell.date)} — Hôm nay`,
                    weekend: `${formatDateVn(cell.date)} — Ngày nghỉ`,
                    future: formatDateVn(cell.date),
                  }[cell.status] || formatDateVn(cell.date);
              const annNote = cell.has_announcement ? ` · Thông báo: ${(cell.announcement_titles || []).join(', ')}` : '';
              return (
                <button
                  key={cell.day}
                  type="button"
                  onClick={() => setSelectedCalDay(cell)}
                  title={`${statusTitle}${annNote} (Bấm để xem chi tiết)`}
                  className={`relative h-8 rounded-lg flex items-center justify-center cursor-pointer hover:ring-2 hover:ring-orange-300 transition ${cls}`}
                >
                  {cell.day}
                  {cell.is_holiday && (
                    <span className={`absolute top-1 right-1 w-1.5 h-1.5 rounded-full ${cell.status === 'today' ? 'bg-white' : 'bg-purple-500'}`} />
                  )}
                  {cell.has_announcement && (
                    <span className={`absolute top-1 left-1 w-1.5 h-1.5 rounded-full ${cell.status === 'today' ? 'bg-white' : 'bg-orange-500'}`} />
                  )}
                </button>
              );
            })}
          </div>
        </div>

        <div className="lg:col-span-7 bg-white rounded-xl border border-slate-200 shadow-xs overflow-hidden flex flex-col">
          <div className="px-5 py-4 border-b border-slate-200 flex items-center justify-between">
            <h2 className="text-sm font-semibold text-slate-900">Đơn gần đây</h2>
            <button onClick={() => setActiveNav('my_requests')} className="text-xs font-medium text-orange-600 hover:text-orange-700">
              Xem tất cả
            </button>
          </div>
          <div className="divide-y divide-slate-100 flex-1">
            {myLeaves.requests.slice(0, 5).map((r) => (
              <div key={r.id} className="px-5 py-3.5 flex items-center justify-between gap-4 hover:bg-slate-50/70">
                <div className="min-w-0">
                  <div className="flex items-center gap-2">
                    <span className="text-sm font-medium text-slate-900">{r.leave_type_name}</span>
                    <span className="text-xs text-slate-500 tabular-nums">· {r.total_days} ngày</span>
                    {r.sla_paused && <StatusBadge status="asking" text="Cần làm rõ" />}
                  </div>
                  <div className="text-xs text-slate-500 mt-0.5 tabular-nums">
                    {r.request_code} · {formatDateVn(r.start_at)} → {formatDateVn(r.end_at)}
                  </div>
                </div>
                <div className="flex items-center gap-2 shrink-0">
                  <StatusBadge status={r.status} text={LEAVE_STATUS_VI[r.status] || r.status} />
                  {['pending_approval', 'pending_employee_confirm', 'pending_unpaid_confirm'].includes(r.status) && (
                    <button onClick={() => setCancelReqModal(r)} className="text-xs font-medium text-red-600 hover:text-red-700">
                      Hủy
                    </button>
                  )}
                </div>
              </div>
            ))}
            {myLeaves.requests.length === 0 && (
              <div className="p-6 text-center text-xs text-slate-400">Chưa có đơn xin nghỉ nào.</div>
            )}
          </div>
        </div>
      </div>
    </div>
  );

  const renderMyRequests = () => (
    <div className="space-y-6">
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <h1 className="text-xl font-semibold text-slate-900">Đơn từ của tôi</h1>
        <div className="flex items-center gap-2">
          {hasExplainableIssue && (
            <button onClick={() => openExplainForDate()} className="inline-flex items-center gap-1.5 px-3 py-2 rounded-lg border border-amber-300 bg-amber-50 text-xs font-medium text-amber-800 hover:bg-amber-100">
              <AlertTriangle className="w-3.5 h-3.5 text-amber-600" />
              Giải trình ({explainableIssues.length})
            </button>
          )}
          <button onClick={() => setOtDrawerOpen(true)} className="px-3 py-2 rounded-lg border border-slate-300 bg-white text-xs font-medium text-slate-700 hover:bg-slate-50">
            Đăng ký OT
          </button>
          <button onClick={() => setLeaveDrawerOpen(true)} className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg bg-orange-600 text-xs font-medium text-white hover:bg-orange-700">
            <Plus className="w-3.5 h-3.5" />
            Tạo đơn nghỉ
          </button>
        </div>
      </div>

      {hasExplainableIssue && (
        <div className="rounded-xl border border-amber-200 bg-amber-50/80 px-4 py-3 flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2.5 text-xs">
            <AlertTriangle className="w-4 h-4 text-amber-600 shrink-0" />
            <span className="font-semibold text-amber-950">
              Cần giải trình ngày {formatDateVn(explainableIssues[0].work_date)}
            </span>
            <span className="text-amber-800">
              {explainableIssues[0].label}
              {explainableIssues.length > 1 ? ` (+${explainableIssues.length - 1} ngày khác)` : ''}
            </span>
          </div>
          <button
            onClick={() => openExplainForDate(explainableIssues[0].work_date)}
            className="shrink-0 px-3 py-1.5 rounded-lg bg-amber-600 text-white text-xs font-medium hover:bg-amber-700"
          >
            Giải trình ngay
          </button>
        </div>
      )}

      <div className="bg-white rounded-xl border border-slate-200 shadow-xs overflow-hidden">
        <div className="overflow-x-auto">
          <table className="w-full text-left border-collapse text-sm">
            <thead>
              <tr className="border-b border-slate-200 bg-slate-50/80 text-xs font-semibold text-slate-500 uppercase tracking-wider">
                <th className="py-3 px-4">Mã đơn</th>
                <th className="py-3 px-4">Loại đơn</th>
                <th className="py-3 px-4">Thời gian</th>
                <th className="py-3 px-4">Trạng thái</th>
                <th className="py-3 px-4 text-right">Thao tác</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {myLeaves.requests.map((r) => (
                <tr key={r.id} onClick={() => setSelectedRequest(r)} className="hover:bg-slate-50/70 cursor-pointer">
                  <td className="py-3.5 px-4 font-mono text-xs text-slate-600">{r.request_code}</td>
                  <td className="py-3.5 px-4 font-medium text-slate-900">
                    {r.leave_type_name}
                    {r.requires_two_level && <span className="ml-1.5 text-[10px] px-1.5 py-0.5 rounded bg-orange-100 text-orange-700">2 cấp</span>}
                  </td>
                  <td className="py-3.5 px-4 text-xs text-slate-600 tabular-nums">
                    {formatDateVn(r.start_at)} → {formatDateVn(r.end_at)} ({r.total_days} ngày)
                  </td>
                  <td className="py-3.5 px-4">
                    <StatusBadge status={r.sla_paused ? 'asking' : r.status} text={r.sla_paused ? 'Chờ bạn làm rõ' : (LEAVE_STATUS_VI[r.status] || r.status)} />
                  </td>
                  <td className="py-3.5 px-4 text-right space-x-2" onClick={(e) => e.stopPropagation()}>
                    <button
                      type="button"
                      onClick={() => setSelectedRequest(r)}
                      className="text-xs font-medium text-orange-600 hover:underline"
                    >
                      Chi tiết
                    </button>
                    {r.status === 'pending_employee_confirm' && (
                      <button
                        onClick={async () => {
                          await apiJson(`/api/v1/leaves/${r.id}/confirm-on-behalf`, { method: 'POST', body: JSON.stringify({ accept: true }) });
                          addToast('Đã xác nhận đơn tạo hộ.', 'success');
                          await loadAllForUser(user);
                        }}
                        className="text-xs font-medium text-emerald-700 hover:underline"
                      >
                        Xác nhận đơn hộ
                      </button>
                    )}
                    {r.status === 'pending_unpaid_confirm' && (
                      <button
                        onClick={async () => {
                          await apiJson(`/api/v1/leaves/${r.id}/confirm-unpaid-split`, { method: 'POST', body: JSON.stringify({ accept: true }) });
                          addToast('Đã đồng ý tách phần vượt sang Không lương.', 'success');
                          await loadAllForUser(user);
                        }}
                        className="text-xs font-medium text-emerald-700 hover:underline"
                      >
                        Chốt tách KL
                      </button>
                    )}
                    {(r.doc_status === 'pending_doc' || r.doc_status === 'overdue') && (
                      <button
                        onClick={async () => {
                          const ref = prompt('Nhập mã / tên chứng từ bổ sung:');
                          if (!ref) return;
                          await apiJson(`/api/v1/leaves/${r.id}/document`, { method: 'POST', body: JSON.stringify({ doc_reference: ref }) });
                          addToast('Đã nộp chứng từ.', 'success');
                          await loadAllForUser(user);
                        }}
                        className="text-xs font-medium text-amber-700 hover:underline"
                      >
                        Nộp chứng từ
                      </button>
                    )}
                    {r.sla_paused && (
                      <button
                        onClick={async () => {
                          const rep = prompt(`Quản lý hỏi: "${r.clarification_note || ''}". Nhập phản hồi:`);
                          if (!rep) return;
                          await apiJson(`/api/v1/leaves/${r.id}/reply-clarification`, { method: 'POST', body: JSON.stringify({ reply: rep }) });
                          addToast('Đã phản hồi làm rõ và tiếp tục SLA.', 'success');
                          await loadAllForUser(user);
                        }}
                        className="text-xs font-medium text-blue-700 hover:underline"
                      >
                        Trả lời làm rõ
                      </button>
                    )}
                    {['pending_approval', 'pending_employee_confirm', 'pending_unpaid_confirm'].includes(r.status) && (
                      <button onClick={() => setCancelReqModal(r)} className="text-xs font-medium text-red-600 hover:text-red-700">
                        Hủy đơn
                      </button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );

  const renderMyPrivacy = () => (
    <div className="max-w-3xl space-y-6">
      <h1 className="text-xl font-semibold text-slate-900">Quyền riêng tư (Nghị định 13)</h1>
      <div className="bg-white rounded-xl border border-slate-200 divide-y divide-slate-200 shadow-xs">
        <div className="p-5 flex flex-col sm:flex-row sm:items-center justify-between gap-4">
          <div className="flex items-center gap-2">
            <ScanFace className="w-4 h-4 text-slate-700" />
            <h3 className="text-sm font-semibold text-slate-900">Sinh trắc học khuôn mặt</h3>
            <StatusBadge
              status={myStatus?.has_face_registered ? 'on_time' : 'neutral'}
              text={myStatus?.has_face_registered ? 'Đang bật' : myStatus?.attendance_mode === 'alternative_pin' ? 'Đã chuyển PIN/Nội bộ' : 'Chưa đăng ký'}
            />
          </div>
          {myStatus?.has_face_registered && (
            <button onClick={() => setWithdrawModalOpen(true)} className="shrink-0 px-3.5 py-2 rounded-lg border border-red-200 bg-red-50 text-xs font-medium text-red-700 hover:bg-red-100">
              Rút lại đồng ý
            </button>
          )}
        </div>

        <div className="p-5 space-y-3">
          {(() => {
            const zSt = myStatus?.zalo_status || 'unlinked';
            const isLinkedOrPending = zSt === 'active' || zSt === 'pending_hr';
            const zLabel = zSt === 'active' ? 'Đã liên kết' : zSt === 'pending_hr' ? 'Chờ HR duyệt' : 'Chưa liên kết';
            const zBadge = zSt === 'active' ? 'on_time' : zSt === 'pending_hr' ? 'pending' : 'neutral';
            const zName = myStatus?.zalo_display_name || (myStatus?.zalo_user_id ? `Zalo (${myStatus.zalo_user_id.slice(0, 10)}...)` : '');
            return (
              <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
                <div>
                  <div className="flex items-center gap-2">
                    <Send className="w-4 h-4 text-blue-600" />
                    <h3 className="text-sm font-semibold text-slate-900">Zalo Bot Chấm Công</h3>
                    <StatusBadge status={zBadge} text={zLabel} />
                  </div>
                  {isLinkedOrPending && zName && (
                    <div className="text-xs text-slate-600 mt-1.5">
                      Tài khoản Zalo: <strong className="text-slate-900">{zName}</strong>
                    </div>
                  )}
                </div>
                <div className="flex flex-wrap items-center gap-2 shrink-0">
                  <button
                    onClick={async () => {
                      const tok = await apiJson('/api/v1/onboarding/zalo-token', { method: 'POST' });
                      setZaloTokenBox(tok);
                      addToast(`Đã tạo mã liên kết ${tok.command}`, 'info');
                    }}
                    className="px-3.5 py-2 rounded-lg border border-slate-300 bg-white text-xs font-medium text-slate-700 hover:bg-slate-50"
                  >
                    {isLinkedOrPending ? 'Đổi tài khoản Zalo' : 'Liên kết Zalo'}
                  </button>
                  {isLinkedOrPending && (
                    <button
                      onClick={async () => {
                        if (!confirm('Bạn có chắc chắn muốn xóa liên kết tài khoản Zalo hiện tại?')) return;
                        try {
                          await apiJson('/api/v1/onboarding/me/unlink-zalo', { method: 'POST' });
                          setZaloTokenBox(null);
                          addToast('Đã xóa liên kết tài khoản Zalo.', 'success');
                          await loadSelfData();
                        } catch (err) {
                          addToast(err.message, 'error');
                        }
                      }}
                      className="px-3.5 py-2 rounded-lg border border-red-200 bg-red-50 text-xs font-medium text-red-700 hover:bg-red-100"
                    >
                      Xóa liên kết
                    </button>
                  )}
                </div>
              </div>
            );
          })()}
          {zaloTokenBox && (
            <div className="p-3 rounded-lg bg-slate-50 border border-slate-200 flex items-center gap-4 text-xs">
              <img src={zaloTokenBox.qr_data_uri} alt="QR Zalo" className="w-20 h-20 rounded border bg-white p-1" />
              <div>
                <div className="font-mono font-bold text-sm text-slate-900">{zaloTokenBox.command}</div>
                <div className="text-slate-500 mt-1">Quét QR hoặc nhắn mã này cho Bot trên Zalo (hiệu lực 5 phút).</div>
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );

  const renderManagerApprovals = () => {
    const activeRows = mgrTab === 'pending' ? pendingTasks : approvalHistory;
    return (
      <div className="space-y-6">
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
          <h1 className="text-xl font-semibold text-slate-900">Phê duyệt</h1>
          <button onClick={() => setActiveNav('mgr_team')} className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg border border-slate-300 bg-white text-xs font-medium text-slate-700 hover:bg-slate-50">
            <CalendarDays className="w-3.5 h-3.5 text-slate-500" />
            Lịch nhóm
          </button>
        </div>

        <div className="border-b border-slate-200 flex items-center gap-6 text-sm">
          {[
            { id: 'pending', label: 'Chờ duyệt', count: pendingTasks.length },
            { id: 'history', label: 'Lịch sử', count: approvalHistory.length },
          ].map((t) => (
            <button
              key={t.id}
              onClick={() => setMgrTab(t.id)}
              className={`pb-3 font-medium border-b-2 transition-colors flex items-center gap-2 ${
                mgrTab === t.id ? 'border-orange-600 text-orange-600' : 'border-transparent text-slate-500 hover:text-slate-800'
              }`}
            >
              {t.label}
              <span className={`px-2 py-0.5 rounded-full text-xs ${mgrTab === t.id ? 'bg-orange-50 text-orange-700' : 'bg-slate-100 text-slate-600'}`}>
                {t.count}
              </span>
            </button>
          ))}
        </div>

        {pendingNewEmployeesForMe.length > 0 && (
          <div id="approvals-new-employees" className="bg-white rounded-xl border border-orange-200 shadow-xs overflow-hidden">
            <div className="px-5 py-3.5 border-b border-orange-100 bg-orange-50/40 flex items-center justify-between">
              <h2 className="text-sm font-semibold text-slate-900">Hồ sơ nhân viên mới chờ duyệt</h2>
              <span className="px-2 py-0.5 rounded-full bg-orange-100 text-orange-700 text-xs font-semibold tabular-nums">
                {pendingNewEmployeesForMe.length}
              </span>
            </div>
            <div className="divide-y divide-slate-100">
              {pendingNewEmployeesForMe.map((e) => (
                <div key={e.id} className="px-5 py-3.5 flex flex-wrap items-center justify-between gap-3 hover:bg-slate-50/70">
                  <div>
                    <div className="text-sm font-medium text-slate-900">
                      {e.full_name} <span className="text-xs font-mono text-slate-500">({e.employee_code})</span>
                    </div>
                    <div className="text-xs text-slate-500 mt-0.5">
                      {e.dept_name || 'Chưa phân phòng ban'} · Đăng ký qua Kiosk
                    </div>
                  </div>
                  <button
                    onClick={() => handleApproveNewEmployee(e)}
                    className="px-3.5 py-1.5 rounded-lg bg-orange-600 text-white text-xs font-medium hover:bg-orange-700"
                  >
                    Duyệt kích hoạt
                  </button>
                </div>
              ))}
            </div>
          </div>
        )}

        {hasRole(user, 'hr') && pendingZalo.length > 0 && (
          <div id="approvals-zalo-links" className="bg-white rounded-xl border border-blue-200 shadow-xs overflow-hidden">
            <div className="px-5 py-3.5 border-b border-blue-100 bg-blue-50/40 flex items-center justify-between">
              <h2 className="text-sm font-semibold text-slate-900">Liên kết Zalo chờ duyệt</h2>
              <span className="px-2 py-0.5 rounded-full bg-blue-100 text-blue-700 text-xs font-semibold tabular-nums">
                {pendingZalo.length}
              </span>
            </div>
            <div className="divide-y divide-slate-100">
              {pendingZalo.map((z) => (
                <div key={z.id} className="px-5 py-3.5 flex flex-wrap items-center justify-between gap-3 hover:bg-slate-50/70">
                  <div>
                    <div className="text-sm font-medium text-slate-900">
                      {z.employee_name} <span className="text-xs font-mono text-slate-500">({z.employee_code})</span>
                    </div>
                    <div className="text-xs text-slate-500 mt-0.5">
                      {z.is_change_request ? 'Đổi tài khoản Zalo' : 'Liên kết Zalo mới'} · {z.zalo_display_name || z.zalo_user_id}
                    </div>
                  </div>
                  <div className="flex items-center gap-2">
                    <button
                      onClick={async () => {
                        try {
                          await apiJson(`/api/v1/onboarding/zalo-link/${z.id}/review`, {
                            method: 'POST',
                            body: JSON.stringify({ approve: true }),
                          });
                          addToast(`Đã duyệt liên kết Zalo cho ${z.employee_code}.`, 'success');
                          await loadAllForUser(user);
                        } catch (err) {
                          addToast(err.message, 'error');
                        }
                      }}
                      className="px-3.5 py-1.5 rounded-lg bg-orange-600 text-white text-xs font-medium hover:bg-orange-700"
                    >
                      Duyệt
                    </button>
                    <button
                      onClick={async () => {
                        try {
                          await apiJson(`/api/v1/onboarding/zalo-link/${z.id}/review`, {
                            method: 'POST',
                            body: JSON.stringify({ approve: false }),
                          });
                          addToast(`Đã từ chối liên kết Zalo của ${z.employee_code}.`, 'info');
                          await loadAllForUser(user);
                        } catch (err) {
                          addToast(err.message, 'error');
                        }
                      }}
                      className="px-3 py-1.5 rounded-lg border border-slate-300 bg-white text-slate-700 text-xs font-medium hover:bg-slate-50"
                    >
                      Từ chối
                    </button>
                  </div>
                </div>
              ))}
            </div>
          </div>
        )}

        <div className="bg-white rounded-xl border border-slate-200 shadow-xs overflow-hidden">
          <div className="overflow-x-auto">
            <table className="w-full text-left border-collapse">
              <thead>
                <tr className="border-b border-slate-200 bg-slate-50/80 text-xs font-semibold text-slate-500 uppercase tracking-wider">
                  <th className="py-3 px-4">Nhân viên</th>
                  <th className="py-3 px-4">Đơn nghỉ</th>
                  <th className="py-3 px-4">SLA</th>
                  <th className="py-3 px-4">Trạng thái</th>
                  <th className="py-3 px-4 text-right">Thao tác</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 text-sm">
                {activeRows.map((r) => {
                  const reqId = r.leave_request_id || r.id;
                  return (
                    <tr key={r.task_id || r.id} onClick={() => setSelectedRequest(r)} className="hover:bg-slate-50/80 cursor-pointer">
                      <td className="py-3.5 px-4">
                        <div className="font-medium text-slate-900">{r.employee_name}</div>
                        <div className="text-xs text-slate-500">{r.employee_code} · {r.request_code}</div>
                      </td>
                      <td className="py-3.5 px-4">
                        <div className="font-medium text-slate-900">{r.leave_type_name} · {r.total_days} ngày</div>
                        <div className="text-xs text-slate-500 tabular-nums">{formatDateVn(r.start_at)} → {formatDateVn(r.end_at)}</div>
                      </td>
                      <td className="py-3.5 px-4 text-xs tabular-nums">
                        {mgrTab === 'pending' ? (
                          r.sla_paused ? (
                            <span className="text-blue-600 font-medium">Tạm dừng</span>
                          ) : (
                            <span className={r.sla_hours_left <= 2 ? 'text-red-600 font-medium' : 'text-slate-700'}>
                              Còn {r.sla_hours_left}g
                            </span>
                          )
                        ) : '—'}
                      </td>
                      <td className="py-3.5 px-4">
                        <StatusBadge
                          status={r.sla_paused ? 'asking' : r.status}
                          text={r.sla_paused ? 'Đang hỏi thêm' : (LEAVE_STATUS_VI[r.status] || r.status)}
                        />
                      </td>
                      <td className="py-3.5 px-4 text-right" onClick={(e) => e.stopPropagation()}>
                        {mgrTab === 'pending' ? (
                          <div className="inline-flex items-center gap-1.5">
                            <button onClick={() => setSelectedRequest(r)} className="px-2.5 py-1.5 rounded-md border border-slate-300 bg-white text-slate-700 text-xs font-medium hover:bg-slate-50">
                              Chi tiết
                            </button>
                            <button onClick={() => handleApproveLeave(reqId, r.request_code)} className="px-2.5 py-1.5 rounded-md bg-orange-600 text-white text-xs font-medium hover:bg-orange-700">
                              Duyệt
                            </button>
                            <button onClick={() => setRejectModalReq(r)} className="px-2.5 py-1.5 rounded-md border border-slate-300 bg-white text-slate-700 text-xs font-medium hover:bg-slate-50">
                              Từ chối
                            </button>
                          </div>
                        ) : (
                          <button onClick={() => setSelectedRequest(r)} className="text-xs font-medium text-orange-600 hover:underline">
                            Chi tiết
                          </button>
                        )}
                      </td>
                    </tr>
                  );
                })}
                {activeRows.length === 0 && (
                  <tr><td colSpan={5} className="p-6 text-center text-xs text-slate-400">Không có đơn nào.</td></tr>
                )}
              </tbody>
            </table>
          </div>
        </div>

        {(explanations.some((x) => x.status === 'pending') || pendingOtList.length > 0) && (
          <div className="grid md:grid-cols-2 gap-4">
            <div id="approvals-explanations" className="bg-white rounded-xl border border-slate-200 p-4 space-y-3 scroll-mt-20">
              <div className="text-sm font-semibold text-slate-900">Giải trình chờ duyệt</div>
              {explanations.filter((x) => x.status === 'pending').map((ex) => (
                <div key={ex.id} className="p-3 rounded-lg bg-slate-50 border border-slate-200 flex items-center justify-between gap-2 text-xs">
                  <div>
                    <div className="font-semibold text-slate-900">{ex.employee_code} — {ex.employee_name}</div>
                    <div className="text-slate-500">{formatDateVn(ex.work_date)} · {ex.reason_type} ({ex.proposed_out_time || '—'})</div>
                  </div>
                  <div className="flex gap-1.5">
                    <button
                      onClick={async () => {
                        try {
                          await apiJson(`/api/v1/attendance/explanations/${ex.id}/act`, { method: 'POST', body: JSON.stringify({ approve: true }) });
                          addToast('Đã duyệt giải trình & đối chiếu lại công.', 'success');
                          await loadAllForUser(user);
                        } catch (err) {
                          addToast(err.message, 'error');
                        }
                      }}
                      className="px-2.5 py-1 rounded bg-emerald-600 text-white font-medium"
                    >
                      Duyệt
                    </button>
                    <button
                      onClick={async () => {
                        try {
                          await apiJson(`/api/v1/attendance/explanations/${ex.id}/act`, { method: 'POST', body: JSON.stringify({ approve: false }) });
                          await loadAllForUser(user);
                        } catch (err) {
                          addToast(err.message, 'error');
                        }
                      }}
                      className="px-2.5 py-1 rounded border border-slate-300 bg-white"
                    >
                      Từ chối
                    </button>
                  </div>
                </div>
              ))}
            </div>
            <div id="approvals-ot" className="bg-white rounded-xl border border-slate-200 p-4 space-y-3 scroll-mt-20">
              <div className="text-sm font-semibold text-slate-900">Đăng ký OT chờ duyệt</div>
              {pendingOtList.map((ot) => (
                <div key={ot.id} className="p-3 rounded-lg bg-slate-50 border border-slate-200 flex items-center justify-between gap-2 text-xs">
                  <div>
                    <div className="font-semibold text-slate-900">{ot.employee_code} — {ot.employee_name}</div>
                    <div className="text-slate-500">{formatDateVn(ot.work_date)} · {ot.hours} giờ · {ot.reason || 'Làm thêm giờ'}</div>
                  </div>
                  <div className="flex gap-1.5">
                    <button
                      onClick={async () => {
                        try {
                          await apiJson(`/api/v1/attendance/overtime/${ot.id}/act`, { method: 'POST', body: JSON.stringify({ approve: true }) });
                          addToast('Đã duyệt OT.', 'success');
                          await loadAllForUser(user);
                        } catch (err) {
                          addToast(err.message, 'error');
                        }
                      }}
                      className="px-2.5 py-1 rounded bg-emerald-600 text-white font-medium"
                    >
                      Duyệt
                    </button>
                    <button
                      onClick={async () => {
                        try {
                          await apiJson(`/api/v1/attendance/overtime/${ot.id}/act`, { method: 'POST', body: JSON.stringify({ approve: false }) });
                          await loadAllForUser(user);
                        } catch (err) {
                          addToast(err.message, 'error');
                        }
                      }}
                      className="px-2.5 py-1 rounded border border-slate-300 bg-white"
                    >
                      Từ chối
                    </button>
                  </div>
                </div>
              ))}
            </div>
          </div>
        )}
      </div>
    );
  };

  const renderManagerTeam = () => (
    <div className="space-y-6">
      <h1 className="text-xl font-semibold text-slate-900">Lịch nhóm &amp; Ủy quyền</h1>
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-6">
        <div className="lg:col-span-8 bg-white rounded-xl border border-slate-200 p-5 shadow-xs">
          <div className="flex flex-wrap items-center justify-between gap-2 mb-4">
            <h2 className="text-sm font-semibold text-slate-900">Quân số trong tuần (T2–T6)</h2>
            <div className="flex items-center gap-3 text-xs text-slate-500">
              <span className="inline-flex items-center gap-1"><span className="w-2.5 h-2.5 rounded bg-emerald-100 border border-emerald-300" />Đi làm</span>
              <span className="inline-flex items-center gap-1"><span className="w-2.5 h-2.5 rounded bg-blue-600" />Nghỉ</span>
              <span className="inline-flex items-center gap-1"><span className="w-2.5 h-2.5 rounded bg-amber-100 border border-dashed border-amber-500" />Chờ duyệt</span>
            </div>
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-xs text-left border-collapse">
              <thead>
                <tr className="text-slate-500 border-b border-slate-200">
                  <th className="py-2 pr-3 font-medium">Nhân viên</th>
                  {(teamCal.days || []).map((d) => <th key={d} className="py-2 px-1.5 text-center font-medium tabular-nums">{formatDateVn(d).slice(0, 5)}</th>)}
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {(teamCal.rows || []).map((row) => (
                  <tr key={row.employee_id}>
                    <td className="py-2.5 pr-3 font-medium text-slate-800 whitespace-nowrap">{row.full_name} ({row.employee_code})</td>
                    {row.days.map((st, idx) => (
                      <td key={idx} className="py-2 px-1.5 text-center">
                        {st === 'work' && <div className="h-7 rounded-md bg-emerald-50 border border-emerald-200/80" />}
                        {st === 'leave' && <div className="h-7 rounded-md bg-blue-600 text-white font-medium flex items-center justify-center">Nghỉ</div>}
                        {st === 'pending' && <div className="h-7 rounded-md bg-amber-50 border border-dashed border-amber-400 text-amber-700 font-medium flex items-center justify-center">Chờ</div>}
                      </td>
                    ))}
                  </tr>
                ))}
                <tr className="bg-slate-50 font-semibold text-slate-700 tabular-nums">
                  <td className="py-2.5 pr-3">Có mặt</td>
                  {(teamCal.present_counts || []).map((cnt, i) => <td key={i} className="py-2.5 px-1.5 text-center">{cnt}</td>)}
                </tr>
              </tbody>
            </table>
          </div>
        </div>

        <div className="lg:col-span-4 bg-white rounded-xl border border-slate-200 p-5 shadow-xs space-y-4">
          <h2 className="text-sm font-semibold text-slate-900">Ủy quyền duyệt khi vắng mặt</h2>
          <div className="space-y-3 text-xs">
            <div>
              <label className="block font-medium text-slate-700 mb-1">Người nhận ủy quyền</label>
              <select
                value={delForm.delegatee_id}
                onChange={(e) => setDelForm({ ...delForm, delegatee_id: e.target.value })}
                className="w-full px-3 py-2 border border-slate-300 rounded-lg bg-white"
              >
                <option value="">-- Chọn người nhận --</option>
                {employees.filter((e) => e.status === 'active' && e.id !== user.id && ['manager', 'hr', 'admin'].includes(e.role)).map((e) => (
                  <option key={e.id} value={e.id}>{e.employee_code} — {e.full_name} ({ROLE_LABELS_VI[e.role]})</option>
                ))}
              </select>
            </div>
            <div className="grid grid-cols-2 gap-2">
              <input type="date" value={delForm.valid_from} onChange={(e) => setDelForm({ ...delForm, valid_from: e.target.value })} className="px-2.5 py-2 border border-slate-300 rounded-lg" />
              <input type="date" value={delForm.valid_to} onChange={(e) => setDelForm({ ...delForm, valid_to: e.target.value })} className="px-2.5 py-2 border border-slate-300 rounded-lg" />
            </div>
            <button
              onClick={async () => {
                if (!delForm.delegatee_id) return addToast('Chọn người nhận ủy quyền.', 'warning');
                try {
                  await apiJson('/api/v1/hr-setup/delegations', {
                    method: 'POST',
                    body: JSON.stringify({
                      delegatee_id: delForm.delegatee_id,
                      valid_from: `${delForm.valid_from}T00:00:00+07:00`,
                      valid_to: `${delForm.valid_to}T23:59:59+07:00`,
                    }),
                  });
                  addToast('Đã kích hoạt ủy quyền duyệt đơn.', 'success');
                  await loadManagerData();
                } catch (err) {
                  addToast(err.message, 'error');
                }
              }}
              className="w-full py-2 rounded-lg bg-orange-600 text-white font-medium hover:bg-orange-700"
            >
              Kích hoạt ủy quyền
            </button>
          </div>
          <div className="pt-2 border-t border-slate-100 space-y-1.5 text-xs">
            {delegations.map((d) => (
              <div key={d.id} className="p-2 rounded bg-slate-50 border border-slate-200">
                <div><strong>{d.delegator_label}</strong> → <strong>{d.delegatee_label}</strong></div>
                <div className="text-slate-500">{formatDateVn(d.valid_from)} → {formatDateVn(d.valid_to)}</div>
              </div>
            ))}
          </div>
        </div>
      </div>
    </div>
  );

  const renderContent = () => {
    switch (activeNav) {
      case 'my_overview': return renderMyOverview();
      case 'my_requests': return renderMyRequests();
      case 'my_privacy': return renderMyPrivacy();
      case 'mgr_approvals': return renderManagerApprovals();
      case 'mgr_team': return renderManagerTeam();
      case 'hr_dashboard':
        return (
          <HrDashboardView
            hrSummary={hrSummary}
            pendingZalo={pendingZalo}
            employees={employees}
            strangerAlerts={strangerAlerts}
            canMutateHr={hasRole(user, 'hr')}
            canApproveNewEmp={hasRole(user, 'hr', 'director', 'manager')}
            onRefresh={() => loadAllForUser(user)}
            onToggleBackup={async () => {
              const r = await apiJson('/api/v1/reconciliation/backup-mode', { method: 'POST', body: JSON.stringify({ enabled: !hrSummary.backup_mode }) });
              addToast(r.backup_mode ? 'Đã bật chế độ chấm công dự phòng.' : 'Đã tắt chế độ dự phòng.', r.backup_mode ? 'warning' : 'success');
              await loadHrAndAdminData(user);
            }}
            onGoPayroll={() => setActiveNav('hr_payroll')}
            onGoApprovals={(section) => {
              setMgrTab('pending');
              setActiveNav('mgr_approvals');
              if (section === 'explanations' || section === 'ot') {
                const targetId = section === 'explanations' ? 'approvals-explanations' : 'approvals-ot';
                setTimeout(() => {
                  const el = document.getElementById(targetId);
                  if (el) el.scrollIntoView({ behavior: 'smooth', block: 'center' });
                }, 120);
              }
            }}
            onGoEmployees={() => setActiveNav('hr_employees')}
            onChangePeriod={async (period, refDate) => {
              try {
                const qs = new URLSearchParams({ period });
                if (refDate) qs.set('ref_date', refDate);
                const sum = await apiJson(`/api/v1/reconciliation/hr-summary?${qs.toString()}`);
                setHrSummary(sum);
              } catch (err) {
                addToast(err.message, 'error');
              }
            }}
            onSelectEmployee={setSelectedEmployee}
            onApproveNewEmp={handleApproveNewEmployee}
            onReviewZalo={async (id, approve) => {
              await apiJson(`/api/v1/onboarding/zalo-link/${id}/review`, { method: 'POST', body: JSON.stringify({ approve }) });
              addToast('Đã xác nhận liên kết Zalo.', 'success');
              await loadAllForUser(user);
            }}
            onResolveStranger={async (id, action) => {
              await apiJson(`/api/v1/reconciliation/stranger-alerts/${id}/resolve`, { method: 'POST', body: JSON.stringify({ action }) });
              addToast('Đã đóng cảnh báo camera.', 'info');
              await loadHrAndAdminData(user);
            }}
            onInspectStranger={(a) => {
              setInspectingStranger(a);
              setStrangerEmpId('');
              setStrangerPunchType('check_in');
              setStrangerNote('');
            }}
            onToast={addToast}
          />
        );
      case 'hr_employees':
        return (
          <HrEmployeesView
            employees={employees}
            departments={departments}
            canManageHr={hasRole(user, 'hr')}
            isAdmin={hasRole(user, 'admin')}
            onSelectEmployee={setSelectedEmployee}
            onOpenAddEmp={() => setAddEmpOpen(true)}
            onOpenDeptBal={() => setDeptBalOpen(true)}
            onChangePeriod={async (period, refDate) => {
              try {
                const qs = new URLSearchParams({ period });
                if (refDate) qs.set('ref_date', refDate);
                const list = await apiJson(`/api/v1/hr-setup/employees?${qs.toString()}`);
                setEmployees(list);
              } catch (err) {
                addToast(err.message, 'error');
              }
            }}
            onAssignRole={async (empId, role) => {
              await apiJson(`/api/v1/hr-setup/employees/${empId}/role`, { method: 'PUT', body: JSON.stringify({ role }) });
              addToast(`Đã cập nhật vai trò → ${ROLE_LABELS_VI[role]}.`, 'success');
              await loadHrAndAdminData(user);
            }}
          />
        );
      case 'hr_payroll':
        return (
          <HrPayrollView
            periods={periods}
            adjustments={adjustments}
            hrSummary={hrSummary}
            periodSummary={periodSummary}
            selectedPeriodCode={selectedPeriodCode}
            canMutateHr={hasRole(user, 'hr', 'director')}
            onSelectPeriodCode={setSelectedPeriodCode}
            onGoApprovals={() => {
              setMgrTab('pending');
              setActiveNav('mgr_approvals');
            }}
            onReconcileDate={async (work_date) => {
              try {
                const res = await apiJson('/api/v1/reconciliation/reconcile-date', { method: 'POST', body: JSON.stringify({ work_date }) });
                addToast(`Đã đối chiếu ${work_date} cho ${res.reconciled_count} nhân sự.`, 'success');
                await loadHrAndAdminData(user);
                if (selectedPeriodCode) await loadPeriodSummary(selectedPeriodCode);
              } catch (err) {
                addToast(err.message, 'error');
              }
            }}
            onLockPeriod={async (id, code) => {
              if (!confirm(`Xác nhận chốt & khóa sổ kỳ công ${code}? Sau khi khóa, mọi điều chỉnh phát sinh sẽ tự động ghi nhận sang kỳ kế tiếp.`)) return;
              try {
                await apiJson(`/api/v1/reconciliation/periods/${id}/lock`, { method: 'POST' });
                addToast(`Đã chốt & khóa sổ kỳ công ${code}.`, 'success');
                await loadHrAndAdminData(user);
                await loadPeriodSummary(code);
              } catch (err) {
                addToast(err.message, 'error');
              }
            }}
            onCreatePeriod={async (body) => {
              try {
                await apiJson('/api/v1/hr-setup/payroll-periods', { method: 'POST', body: JSON.stringify(body) });
                addToast(`Đã tạo kỳ công ${body.period_code}.`, 'success');
                await loadHrAndAdminData(user);
                setSelectedPeriodCode(body.period_code);
                await loadPeriodSummary(body.period_code);
              } catch (err) {
                addToast(err.message, 'error');
              }
            }}
            onDownloadCsv={async (code, mode = 'summary') => {
              try {
                const res = await apiFetch(`/api/v1/reconciliation/reports/period/${encodeURIComponent(code)}/csv?mode=${mode}`);
                const blob = await res.blob();
                const a = document.createElement('a');
                a.href = URL.createObjectURL(blob);
                a.download = mode === 'summary' ? `bang_tong_hop_cong_${code}.csv` : `bang_cong_chi_tiet_${code}.csv`;
                a.click();
                addToast(`Đã xuất ${mode === 'summary' ? 'bảng tổng hợp công' : 'chi tiết chấm công'} kỳ ${code}.`, 'success');
                await loadPeriodSummary(code);
              } catch (err) {
                addToast(err.message, 'error');
              }
            }}
          />
        );
      case 'admin_config':
        return (
          <AdminConfigView
            shifts={shifts}
            holidays={holidays}
            policies={policies}
            employees={employees}
            currentUser={user}
            isAdmin={hasRole(user, 'admin')}
            canManageSchedule={hasRole(user, 'admin', 'hr', 'director')}
            aiModelStatus={aiModelStatus}
            onNotify={addToast}
            onSavePolicies={async (updates) => {
              if (!Object.keys(updates).length) return addToast('Không có thay đổi nào.', 'info');
              try {
                await apiJson('/api/v1/hr-setup/policies', { method: 'PUT', body: JSON.stringify({ updates, reason: 'Cập nhật trên Enterprise Portal' }) });
                addToast('Đã lưu tham số quy chế.', 'success');
                await loadHrAndAdminData(user);
              } catch (err) {
                addToast(err.message, 'error');
              }
            }}
            onCreateShift={async (body) => {
              try {
                await apiJson('/api/v1/hr-setup/shifts', { method: 'POST', body: JSON.stringify(body) });
                addToast('Đã thêm ca làm việc.', 'success');
                await loadHrAndAdminData(user);
              } catch (err) {
                addToast(err.message, 'error');
              }
            }}
            onUpdateShift={async (shiftId, body) => {
              try {
                await apiJson(`/api/v1/hr-setup/shifts/${shiftId}`, { method: 'PUT', body: JSON.stringify(body) });
                addToast('Đã cập nhật ca làm việc.', 'success');
                await loadHrAndAdminData(user);
              } catch (err) {
                addToast(err.message, 'error');
              }
            }}
            onDeleteShift={async (shiftId, name) => {
              try {
                const res = await apiJson(`/api/v1/hr-setup/shifts/${shiftId}`, { method: 'DELETE' });
                addToast(res.message || `Đã xóa ca ${name}.`, 'info');
                await loadHrAndAdminData(user);
              } catch (err) {
                addToast(err.message, 'error');
              }
            }}
            onCreateHoliday={async (body) => {
              try {
                await apiJson('/api/v1/hr-setup/holidays', { method: 'POST', body: JSON.stringify(body) });
                addToast('Đã thêm ngày lễ vào cơ sở dữ liệu.', 'success');
                await loadHrAndAdminData(user);
                if (!user?.is_system_account) await loadMyCalendar(myCalendar?.year, myCalendar?.month);
                return true;
              } catch (err) {
                addToast(err.message, 'error');
                return false;
              }
            }}
            onUpdateHoliday={async (holidayId, body) => {
              try {
                await apiJson(`/api/v1/hr-setup/holidays/${holidayId}`, { method: 'PUT', body: JSON.stringify(body) });
                addToast('Đã cập nhật ngày lễ.', 'success');
                await loadHrAndAdminData(user);
                if (!user?.is_system_account) await loadMyCalendar(myCalendar?.year, myCalendar?.month);
                return true;
              } catch (err) {
                addToast(err.message, 'error');
                return false;
              }
            }}
            onDeleteHoliday={async (holidayId, name) => {
              try {
                await apiJson(`/api/v1/hr-setup/holidays/${holidayId}`, { method: 'DELETE' });
                addToast(`Đã xóa ngày lễ ${name}.`, 'info');
                await loadHrAndAdminData(user);
                if (!user?.is_system_account) await loadMyCalendar(myCalendar?.year, myCalendar?.month);
                return true;
              } catch (err) {
                addToast(err.message, 'error');
                return false;
              }
            }}
            onAssignRoles={async (empId, roles, exemptAtt) => {
              try {
                await apiJson(`/api/v1/hr-setup/employees/${empId}/role`, {
                  method: 'PUT',
                  body: JSON.stringify({ roles, exempt_attendance: exemptAtt }),
                });
                addToast('Đã cập nhật phân quyền đa vai trò.', 'success');
                await loadHrAndAdminData(user);
              } catch (err) {
                addToast(err.message, 'error');
              }
            }}
            onActAiModel={async (action, targetVer) => {
              const r = await apiJson('/api/v1/hr-setup/ai-model-action', {
                method: 'POST',
                body: JSON.stringify({ action, target_version: targetVer }),
              });
              setAiModelStatus((prev) => ({ ...(prev || {}), ...r }));
              addToast(`Mô hình AI: ${r.model_version} (${r.reencrypt_status}).`, 'success');
              await loadHrAndAdminData(user);
            }}
            onSaveGeminiConfig={async (payload) => {
              try {
                const g = await apiJson('/api/v1/hr-setup/gemini-config', {
                  method: 'PUT',
                  body: JSON.stringify(payload),
                });
                setAiModelStatus((prev) => ({ ...(prev || {}), gemini: g }));
                addToast('Đã lưu cấu hình Gemini API.', 'success');
              } catch (err) {
                addToast(err.message, 'error');
              }
            }}
            onTestGeminiConfig={async () => {
              try {
                const res = await apiJson('/api/v1/hr-setup/gemini-config/test', { method: 'POST' });
                if (res.gemini) {
                  setAiModelStatus((prev) => ({ ...(prev || {}), gemini: res.gemini }));
                }
                addToast(res.message, res.ok ? 'success' : 'error');
                return res;
              } catch (err) {
                addToast(err.message, 'error');
                return { ok: false, status: 'error', message: err.message };
              }
            }}
          />
        );
      case 'admin_kiosks':
        return (
          <AdminKiosksAndAuditView
            mode="kiosks"
            kiosks={kiosks}
            auditLogs={auditLogs}
            onSyncDevice={async (id, name) => {
              await apiJson(`/api/v1/attendance/devices/${id}/sync`, { method: 'POST' });
              addToast(`Đã đồng bộ thiết bị ${name}.`, 'success');
              await loadHrAndAdminData(user);
            }}
            onCreateDevice={async (body) => {
              await apiJson('/api/v1/hr-setup/devices', { method: 'POST', body: JSON.stringify(body) });
              addToast(`Đã thêm Kiosk ${body.device_code}.`, 'success');
              await loadHrAndAdminData(user);
            }}
            onUpdateDevice={async (devId, body) => {
              await apiJson(`/api/v1/hr-setup/devices/${devId}`, { method: 'PUT', body: JSON.stringify(body) });
              addToast('Đã cập nhật thông tin thiết bị.', 'success');
              await loadHrAndAdminData(user);
            }}
            onDeleteDevice={async (devId, name) => {
              const res = await apiJson(`/api/v1/hr-setup/devices/${devId}`, { method: 'DELETE' });
              addToast(res.message || `Đã vô hiệu hóa thiết bị ${name}.`, 'info');
              await loadHrAndAdminData(user);
            }}
            onOpenKioskMode={() => window.open('/kiosk', '_blank')}
          />
        );
      case 'admin_audit':
        return <AdminKiosksAndAuditView mode="audit" kiosks={kiosks} auditLogs={auditLogs} />;
      default:
        return user.is_system_account ? renderManagerApprovals() : renderMyOverview();
    }
  };

  const initials = user.full_name.trim().split(/\s+/).slice(-2).map((w) => w[0]).join('').toUpperCase();
  const isMgr = hasRole(user, 'manager', 'hr', 'director');
  const currentPeriodObj = periods.find((p) => p.period_code === selectedPeriodCode) || periods[0];

  return (
    <div className="min-h-screen bg-slate-50 text-slate-900 flex">
      {mobileMenuOpen && (
        <div className="fixed inset-0 z-30 bg-slate-900/40 lg:hidden" onClick={() => setMobileMenuOpen(false)} />
      )}

      <aside className={`fixed inset-y-0 left-0 z-40 w-64 bg-white border-r border-slate-200 flex flex-col transform transition-transform duration-200 lg:translate-x-0 lg:sticky lg:top-0 lg:h-screen lg:shrink-0 ${mobileMenuOpen ? 'translate-x-0' : '-translate-x-full'}`}>
        <div className="h-14 shrink-0 px-4 border-b border-slate-200 flex items-center justify-between">
          <div className="flex items-center gap-2.5">
            <div className="w-7 h-7 rounded-lg bg-orange-600 text-white font-bold text-xs flex items-center justify-center shadow-xs">GST</div>
            <span className="text-sm font-semibold text-slate-900 tracking-tight">Workforce</span>
          </div>
          <button onClick={() => setMobileMenuOpen(false)} className="lg:hidden p-1 text-slate-500"><X className="w-5 h-5" /></button>
        </div>

        <nav className="flex-1 overflow-y-auto p-3 space-y-5">
          {navGroups.map((group) => (
            <div key={group.title}>
              <div className="px-2.5 mb-1.5 text-[11px] font-semibold uppercase tracking-wider text-slate-400">{group.title}</div>
              <div className="space-y-0.5">
                {group.items.map((item) => {
                  const Icon = item.icon;
                  const active = activeNav === item.id;
                  return (
                    <button
                      key={item.id}
                      onClick={() => {
                        setActiveNav(item.id);
                        setMobileMenuOpen(false);
                      }}
                      className={`w-full flex items-center justify-between px-2.5 py-2 rounded-lg text-sm font-medium transition-colors ${
                        active ? 'bg-orange-50 text-orange-700' : 'text-slate-600 hover:bg-slate-100 hover:text-slate-900'
                      }`}
                    >
                      <span className="flex items-center gap-2.5 truncate">
                        <Icon className={`w-4 h-4 shrink-0 ${active ? 'text-orange-600' : 'text-slate-400'}`} />
                        <span className="truncate">{item.label}</span>
                      </span>
                      {item.badge > 0 && (
                        <span className={`px-1.5 py-0.5 rounded-full text-[11px] font-semibold tabular-nums ${item.badgeDanger ? 'bg-red-100 text-red-700' : active ? 'bg-orange-200/70 text-orange-800' : 'bg-slate-100 text-slate-600'}`}>
                          {item.badge}
                        </span>
                      )}
                    </button>
                  );
                })}
              </div>
            </div>
          ))}
        </nav>
      </aside>

      <div className="flex-1 flex flex-col min-w-0">
        <header className="h-14 bg-white border-b border-slate-200 px-4 sm:px-6 flex items-center justify-between gap-4 sticky top-0 z-20">
          <div className="flex items-center gap-3">
            <button onClick={() => setMobileMenuOpen(true)} className="lg:hidden p-1.5 rounded-lg text-slate-500 hover:bg-slate-100">
              <Menu className="w-5 h-5" />
            </button>
            <div className="hidden sm:flex items-center gap-2 text-xs text-slate-500">
              <span className="font-medium text-slate-800">
                {currentPeriodObj ? `Kỳ công ${currentPeriodObj.period_code}` : 'Cổng Chấm Công'}
              </span>
              {currentPeriodObj && (
                <>
                  <span>·</span>
                  <span className={currentPeriodObj.status === 'locked' ? 'text-emerald-600 font-medium' : 'text-amber-600 font-medium'}>
                    {currentPeriodObj.status === 'locked' ? 'Đã khóa sổ' : 'Đang mở'}
                  </span>
                </>
              )}
            </div>
          </div>

          <div className="flex items-center gap-3">
            {hasRole(user, 'hr', 'director', 'manager', 'admin') && (
              <button
                type="button"
                onClick={() => {
                  setEditingAnn(null);
                  setAnnForm({ title: '', content: '', event_date: '', target_department_id: '' });
                  setAnnModalOpen(true);
                }}
                className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg border border-orange-200 bg-orange-50 text-xs font-medium text-orange-700 hover:bg-orange-100 transition-colors"
              >
                <Send className="w-3.5 h-3.5" />
                <span className="hidden sm:inline">Gửi thông báo</span>
              </button>
            )}
            <div ref={notifRef} className="relative">
              <button type="button" onClick={() => setNotifOpen((v) => !v)} className="relative p-2 rounded-lg text-slate-500 hover:bg-slate-100">
                <Bell className="w-4 h-4" />
                {notifItems.length > 0 && <span className="absolute top-1.5 right-1.5 w-2 h-2 rounded-full bg-orange-600" />}
              </button>
              {notifOpen && (
                <div className="absolute right-0 mt-2 w-80 bg-white rounded-xl shadow-xl border border-slate-200 overflow-hidden z-30">
                  <div className="px-4 py-3 border-b border-slate-100 flex items-center justify-between gap-2">
                    <span className="text-xs font-semibold text-slate-900">Thông báo</span>
                    <button type="button" onClick={() => setNotifOpen(false)} className="text-[11px] text-orange-600 hover:text-orange-700 font-medium">Đóng</button>
                  </div>
                  <div className="divide-y divide-slate-100 text-xs max-h-80 overflow-y-auto">
                    {notifItems.slice(0, 15).map((n) => (
                      <button
                        key={n.id}
                        type="button"
                        onClick={n.onClick}
                        className="w-full text-left p-3 hover:bg-orange-50/70 transition-colors flex items-center justify-between gap-2 cursor-pointer"
                      >
                        <div className="min-w-0">
                          <div className="font-medium text-slate-900 truncate">{n.title}</div>
                          <div className="text-slate-500 mt-0.5 truncate">{n.subtitle}</div>
                        </div>
                        <ChevronRight className="w-3.5 h-3.5 text-slate-400 shrink-0" />
                      </button>
                    ))}
                    {notifItems.length === 0 && <div className="p-4 text-slate-400 text-center">Không có thông báo mới.</div>}
                  </div>
                </div>
              )}
            </div>

            <div className="h-6 w-px bg-slate-200" />
            <div className="flex items-center gap-2.5">
              <div className="w-8 h-8 rounded-full bg-slate-900 text-white text-xs font-semibold flex items-center justify-center">{initials}</div>
              <div className="hidden sm:block text-left">
                <div className="text-xs font-semibold text-slate-900 leading-none">{user.full_name}</div>
                <div className="text-[11px] text-slate-500 mt-1 leading-none">{user.employee_code} · {formatRolesVi(user)}</div>
              </div>
              <button onClick={logout} title="Đăng xuất" className="p-1.5 rounded-lg text-slate-500 hover:text-red-600 hover:bg-red-50">
                <LogOut className="w-4 h-4" />
              </button>
            </div>
          </div>
        </header>

        <main className="flex-1 p-4 sm:p-6 lg:p-8 max-w-7xl w-full mx-auto">{renderContent()}</main>
      </div>

      {/* DRAWERS & MODALS */}
      <Drawer
        open={!!selectedRequest}
        onClose={() => setSelectedRequest(null)}
        title={selectedRequest ? `${selectedRequest.request_code} · ${selectedRequest.leave_type_name}` : ''}
        subtitle={selectedRequest ? `${selectedRequest.employee_name || user?.full_name || ''} (${selectedRequest.employee_code || user?.employee_code || ''})` : ''}
        footer={
          selectedRequest && selectedRequest.task_id ? (
            <>
              <button onClick={() => setAskMoreModalReq(selectedRequest)} className="px-3 py-2 rounded-lg border border-slate-300 bg-white text-xs font-medium text-slate-700 hover:bg-slate-50 inline-flex items-center gap-1.5">
                <HelpCircle className="w-3.5 h-3.5" /> Hỏi thêm
              </button>
              <button onClick={() => setRejectModalReq(selectedRequest)} className="px-3 py-2 rounded-lg border border-red-200 bg-red-50 text-xs font-medium text-red-700 hover:bg-red-100">
                Từ chối
              </button>
              <button onClick={() => handleApproveLeave(selectedRequest.leave_request_id, selectedRequest.request_code)} className="px-4 py-2 rounded-lg bg-orange-600 text-white text-xs font-medium hover:bg-orange-700">
                {selectedRequest.requires_two_level && selectedRequest.step_order === 1 ? 'Duyệt cấp 1' : 'Phê duyệt'}
              </button>
            </>
          ) : selectedRequest && !selectedRequest.task_id && (selectedRequest.sla_paused || selectedRequest.doc_status === 'pending_doc' || selectedRequest.doc_status === 'overdue') ? (
            <>
              {(selectedRequest.doc_status === 'pending_doc' || selectedRequest.doc_status === 'overdue') && (
                <button
                  onClick={async () => {
                    const ref = prompt('Nhập mã / tên chứng từ bổ sung:');
                    if (!ref) return;
                    await apiJson(`/api/v1/leaves/${selectedRequest.id}/document`, { method: 'POST', body: JSON.stringify({ doc_reference: ref }) });
                    addToast('Đã nộp chứng từ.', 'success');
                    setSelectedRequest(null);
                    await loadAllForUser(user);
                  }}
                  className="px-3.5 py-2 rounded-lg border border-amber-300 bg-amber-50 text-xs font-medium text-amber-800 hover:bg-amber-100"
                >
                  Nộp chứng từ
                </button>
              )}
              {selectedRequest.sla_paused && (
                <button
                  onClick={async () => {
                    const rep = prompt(`Yêu cầu làm rõ: "${selectedRequest.clarification_note || ''}". Nhập giải trình / phản hồi của bạn:`);
                    if (!rep) return;
                    await apiJson(`/api/v1/leaves/${selectedRequest.id}/reply-clarification`, { method: 'POST', body: JSON.stringify({ reply: rep }) });
                    addToast('Đã gửi giải trình làm rõ.', 'success');
                    setSelectedRequest(null);
                    await loadAllForUser(user);
                  }}
                  className="px-4 py-2 rounded-lg bg-orange-600 text-white text-xs font-medium hover:bg-orange-700"
                >
                  Gửi giải trình làm rõ
                </button>
              )}
            </>
          ) : null
        }
      >
        {selectedRequest && (
          <div className="space-y-4 text-xs">
            <div className="flex items-center justify-between">
              <span className="text-slate-500">Trạng thái</span>
              <StatusBadge
                status={selectedRequest.sla_paused ? 'asking' : selectedRequest.status}
                text={selectedRequest.sla_paused ? 'Chờ làm rõ' : (LEAVE_STATUS_VI[selectedRequest.status] || selectedRequest.status)}
              />
            </div>

            <div className="grid grid-cols-2 gap-3 p-4 rounded-xl bg-slate-50 border border-slate-200 tabular-nums">
              <div><div className="text-slate-500">Thời gian</div><div className="font-semibold text-slate-900 mt-0.5">{formatDateVn(selectedRequest.start_at)} → {formatDateVn(selectedRequest.end_at)}</div></div>
              <div><div className="text-slate-500">Số ngày</div><div className="font-semibold text-slate-900 mt-0.5">{selectedRequest.total_days} ngày</div></div>
              <div><div className="text-slate-500">Bàn giao công việc</div><div className="font-semibold text-slate-900 mt-0.5">{selectedRequest.handover_to || 'Không yêu cầu'}</div></div>
              <div><div className="text-slate-500">Chứng từ</div><div className="font-semibold text-slate-900 mt-0.5">{selectedRequest.doc_reference || (selectedRequest.doc_status === 'not_required' ? 'Không yêu cầu' : selectedRequest.doc_status || '—')}</div></div>
            </div>

            <div>
              <span className="text-slate-500 block">Lý do gửi đơn</span>
              <p className="text-slate-800 mt-1 p-3 rounded-lg bg-slate-50 border border-slate-100">{selectedRequest.reason || '—'}</p>
            </div>

            {selectedRequest.clarification_note && (
              <div className="p-3 rounded-lg bg-blue-50 border border-blue-200 text-blue-900 space-y-1">
                <div className="font-semibold">Yêu cầu làm rõ / Giải trình</div>
                <div>{selectedRequest.clarification_note}</div>
              </div>
            )}

            {selectedRequest.decision_reason && (
              <div className={`p-3 rounded-lg border space-y-1 ${selectedRequest.status === 'rejected' ? 'bg-red-50 border-red-200 text-red-900' : 'bg-emerald-50 border-emerald-200 text-emerald-900'}`}>
                <div className="font-semibold">{selectedRequest.status === 'rejected' ? 'Nguyên nhân từ chối' : 'Ghi chú phê duyệt'}</div>
                <div>{selectedRequest.decision_reason}</div>
              </div>
            )}

            {Array.isArray(selectedRequest.approval_steps) && selectedRequest.approval_steps.length > 0 && (
              <div className="space-y-1.5">
                <span className="text-slate-500 block">Tiến trình phê duyệt</span>
                <div className="divide-y divide-slate-100 rounded-lg border border-slate-200 overflow-hidden">
                  {selectedRequest.approval_steps.map((st, idx) => (
                    <div key={idx} className="px-3 py-2.5 bg-white flex items-center justify-between gap-2">
                      <div>
                        <div className="font-medium text-slate-900">Cấp {st.step_order} · {st.approver_name}</div>
                        {st.decision_reason && <div className="text-[11px] text-slate-600 mt-0.5">{st.decision_reason}</div>}
                      </div>
                      <div className="text-right shrink-0">
                        <StatusBadge status={st.status} text={LEAVE_STATUS_VI[st.status] || st.status} />
                        {st.acted_at && <div className="text-[10px] text-slate-400 mt-0.5">{formatDateTimeVn(st.acted_at)}</div>}
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            )}
          </div>
        )}
      </Drawer>

      <Drawer
        open={!!selectedEmployee}
        onClose={() => { setSelectedEmployee(null); setEditingEmpProfile(null); }}
        title={selectedEmployee ? `${selectedEmployee.full_name} (${selectedEmployee.employee_code})` : ''}
        subtitle={selectedEmployee ? `${selectedEmployee.dept_name} · ${selectedEmployee.role_title}` : ''}
      >
        {selectedEmployee && (
          <div className="space-y-5 text-xs">
            {/* Chế độ Sửa Hồ Sơ Nhân Viên */}
            {editingEmpProfile ? (
              <div className="p-4 rounded-xl border border-orange-200 bg-orange-50/50 space-y-3">
                <div className="flex items-center justify-between font-semibold text-orange-950">
                  <span>Chỉnh sửa thông tin: {selectedEmployee.employee_code}</span>
                  <button onClick={() => setEditingEmpProfile(null)} className="text-slate-400 hover:text-slate-600"><X className="w-4 h-4" /></button>
                </div>
                <div className="space-y-2">
                  <div>
                    <label className="text-[11px] text-slate-600 block mb-1">Họ và tên</label>
                    <input
                      value={editingEmpProfile.full_name}
                      onChange={(e) => setEditingEmpProfile({ ...editingEmpProfile, full_name: e.target.value })}
                      className="w-full px-3 py-1.5 border border-slate-300 rounded-lg bg-white"
                    />
                  </div>
                  <div>
                    <label className="text-[11px] text-slate-600 block mb-1">Chức danh</label>
                    <input
                      value={editingEmpProfile.role_title}
                      onChange={(e) => setEditingEmpProfile({ ...editingEmpProfile, role_title: e.target.value })}
                      className="w-full px-3 py-1.5 border border-slate-300 rounded-lg bg-white"
                    />
                  </div>
                  <div>
                    <label className="text-[11px] text-slate-600 block mb-1">Phòng ban / Nhóm</label>
                    <select
                      value={editingEmpProfile.department_id || ''}
                      onChange={(e) => setEditingEmpProfile({ ...editingEmpProfile, department_id: e.target.value || null })}
                      className="w-full px-3 py-1.5 border border-slate-300 rounded-lg bg-white"
                    >
                      <option value="">-- Chưa gán phòng ban --</option>
                      {departments.map((d) => (
                        <option key={d.id} value={d.id}>{d.name} ({d.code})</option>
                      ))}
                    </select>
                  </div>
                  <div>
                    <label className="text-[11px] text-slate-600 block mb-1">Quản lý trực tiếp (Duyệt cấp 1)</label>
                    <select
                      value={editingEmpProfile.manager_id || ''}
                      onChange={(e) => setEditingEmpProfile({ ...editingEmpProfile, manager_id: e.target.value || null })}
                      className="w-full px-3 py-1.5 border border-slate-300 rounded-lg bg-white"
                    >
                      <option value="">-- Không có / Tự duyệt --</option>
                      {employees.filter((m) => m.id !== selectedEmployee.id && m.status === 'active').map((m) => (
                        <option key={m.id} value={m.id}>{m.employee_code} — {m.full_name} ({m.role_title || m.role})</option>
                      ))}
                    </select>
                  </div>
                  <div>
                    <label className="text-[11px] text-slate-600 block mb-1">Đổi mật khẩu mới (để trống nếu không đổi)</label>
                    <input
                      type="password"
                      placeholder="Nhập mật khẩu mới..."
                      value={editingEmpProfile.password || ''}
                      onChange={(e) => setEditingEmpProfile({ ...editingEmpProfile, password: e.target.value })}
                      className="w-full px-3 py-1.5 border border-slate-300 rounded-lg bg-white"
                    />
                  </div>
                  <label className="flex items-center gap-2 pt-1 cursor-pointer">
                    <input
                      type="checkbox"
                      checked={editingEmpProfile.exempt_attendance}
                      onChange={(e) => setEditingEmpProfile({ ...editingEmpProfile, exempt_attendance: e.target.checked })}
                      className="w-4 h-4 accent-orange-600"
                    />
                    <span className="text-slate-700">Miễn chấm công (dành cho Ban Giám đốc)</span>
                  </label>
                </div>
                <div className="flex justify-end gap-2 pt-2 border-t border-orange-200">
                  <button onClick={() => setEditingEmpProfile(null)} className="px-3 py-1.5 rounded-lg border border-slate-300 bg-white text-slate-600">Hủy</button>
                  <button
                    onClick={async () => {
                      try {
                        const payload = {
                          full_name: editingEmpProfile.full_name,
                          role_title: editingEmpProfile.role_title,
                          department_id: editingEmpProfile.department_id || null,
                          manager_id: editingEmpProfile.manager_id || null,
                          exempt_attendance: editingEmpProfile.exempt_attendance,
                        };
                        if (editingEmpProfile.password) payload.password = editingEmpProfile.password;
                        await apiJson(`/api/v1/hr-setup/employees/${selectedEmployee.id}`, {
                          method: 'PUT',
                          body: JSON.stringify(payload),
                        });
                        addToast(`Đã cập nhật hồ sơ ${selectedEmployee.employee_code}.`, 'success');
                        setEditingEmpProfile(null);
                        setSelectedEmployee(null);
                        await loadHrAndAdminData(user);
                      } catch (err) {
                        addToast(err.message, 'error');
                      }
                    }}
                    className="px-4 py-1.5 rounded-lg bg-orange-600 text-white font-medium hover:bg-orange-700"
                  >
                    Lưu hồ sơ
                  </button>
                </div>
              </div>
            ) : null}

            <div className="space-y-2.5">
              <h4 className="font-semibold text-slate-900 text-sm">Theo dõi Vắng không phép</h4>
              <div className="grid grid-cols-3 gap-2.5 text-center">
                <div className="p-3 rounded-lg border border-slate-200 bg-slate-50">
                  <div className="text-[11px] text-slate-500">Liên tục</div>
                  <div className="text-base font-bold text-slate-900 mt-1 tabular-nums">{selectedEmployee.absent_consecutive} / 5</div>
                </div>
                <div className="p-3 rounded-lg border border-slate-200 bg-slate-50">
                  <div className="text-[11px] text-slate-500">30 ngày</div>
                  <div className="text-base font-bold text-slate-900 mt-1 tabular-nums">{selectedEmployee.absent_30d} / 5</div>
                </div>
                <div className="p-3 rounded-lg border border-slate-200 bg-slate-50">
                  <div className="text-[11px] text-slate-500">365 ngày</div>
                  <div className="text-base font-bold text-slate-900 mt-1 tabular-nums">{selectedEmployee.absent_365d} / 20</div>
                </div>
              </div>
              <div className="flex items-center justify-between p-3 rounded-lg bg-slate-50 border border-slate-200">
                <span>Miễn trừ kỷ luật: <strong>{selectedEmployee.discipline_exempt ? (selectedEmployee.exempt_reason || 'Có') : 'Không'}</strong></span>
                {hasRole(user, 'hr') && (
                  <button
                    onClick={async () => {
                      const exempt = !selectedEmployee.discipline_exempt;
                      const reason = exempt ? (prompt('Lý do miễn trừ (VD: Nuôi con nhỏ dưới 12 tháng):', 'Nuôi con nhỏ') || 'HR miễn trừ') : '';
                      await apiJson(`/api/v1/hr-setup/employees/${selectedEmployee.id}/discipline-exempt`, {
                        method: 'PUT',
                        body: JSON.stringify({ discipline_exempt: exempt, exempt_reason: reason }),
                      });
                      addToast('Đã cập nhật trạng thái miễn trừ kỷ luật.', 'success');
                      setSelectedEmployee(null);
                      await loadHrAndAdminData(user);
                    }}
                    className="px-2.5 py-1 rounded border border-slate-300 bg-white font-medium hover:bg-slate-100"
                  >
                    {selectedEmployee.discipline_exempt ? 'Tắt miễn trừ' : 'Bật miễn trừ'}
                  </button>
                )}
              </div>
            </div>

            <div className="space-y-2">
              <h4 className="font-semibold text-slate-900 text-sm">Log chấm công gần nhất</h4>
              <div className="divide-y divide-slate-100 border border-slate-200 rounded-xl max-h-60 overflow-y-auto">
                {(selectedEmployee.week_log || []).map((d) => (
                  <div key={d.day} className="px-3.5 py-2 flex items-center justify-between bg-white">
                    <span className="font-medium text-slate-800">{d.day}</span>
                    <span className="text-slate-600 tabular-nums">{d.in_time} – {d.out_time}</span>
                    <StatusBadge status={d.status} text={RECON_STATUS_VI[d.status] || d.status} />
                  </div>
                ))}
                {(selectedEmployee.week_log || []).length === 0 && <div className="p-3 text-slate-400">Chưa có log chấm công gần đây.</div>}
              </div>
            </div>

            <div className="pt-4 border-t border-slate-200 flex flex-wrap gap-2">
              {/* Nút Sửa hồ sơ */}
              {hasRole(user, 'hr', 'admin') && !editingEmpProfile && (
                <button
                  onClick={() => {
                    const foundDept = departments.find((d) => d.name === selectedEmployee.dept_name);
                    setEditingEmpProfile({
                      full_name: selectedEmployee.full_name,
                      role_title: selectedEmployee.role_title || '',
                      department_id: selectedEmployee.department_id || (foundDept ? foundDept.id : ''),
                      manager_id: selectedEmployee.manager_id || '',
                      exempt_attendance: Boolean(selectedEmployee.exempt_attendance),
                      password: '',
                    });
                  }}
                  className="inline-flex items-center gap-1.5 px-3 py-2 rounded-lg border border-slate-300 bg-white text-slate-800 font-medium hover:bg-slate-50"
                >
                  <Edit2 className="w-3.5 h-3.5 text-slate-500" />
                  Sửa hồ sơ
                </button>
              )}

              {(hasRole(user, 'hr') || (hasRole(user, 'director') && selectedEmployee.role === 'hr')) && selectedEmployee.id !== user.id && (
                <button onClick={() => setManualPunchEmp(selectedEmployee)} className="px-3 py-2 rounded-lg bg-orange-600 text-white font-medium hover:bg-orange-700">
                  Chấm tay bổ sung
                </button>
              )}
              {hasRole(user, 'hr', 'admin') && (
                <>
                  <button
                    onClick={async () => {
                      const reason = prompt(`Lý do đặt lại khuôn mặt cho ${selectedEmployee.employee_code}:`);
                      if (!reason) return;
                      await apiJson(`/api/v1/onboarding/employees/${selectedEmployee.id}/reset-face`, { method: 'POST', body: JSON.stringify({ reason }) });
                      addToast(`Đã xóa vector khuôn mặt của ${selectedEmployee.employee_code}.`, 'warning');
                      await loadHrAndAdminData(user);
                    }}
                    className="px-3 py-2 rounded-lg border border-slate-300 bg-white text-slate-700 font-medium hover:bg-slate-50"
                  >
                    Đặt lại Mặt
                  </button>
                  <button
                    onClick={async () => {
                      const res = await apiJson(`/api/v1/onboarding/zalo-token/${selectedEmployee.id}`, { method: 'POST' });
                      prompt(`Mã liên kết Zalo 1 lần cho ${selectedEmployee.employee_code}:`, res.command);
                    }}
                    className="px-3 py-2 rounded-lg border border-slate-300 bg-white text-slate-700 font-medium hover:bg-slate-50"
                  >
                    Cấp mã Zalo
                  </button>
                </>
              )}
              {/* Nút Xóa / Vô hiệu hóa nhân sự */}
              {hasRole(user, 'hr', 'admin') && selectedEmployee.status !== 'resigned' && selectedEmployee.id !== user.id && (
                <button
                  onClick={async () => {
                    if (!confirm(`Xác nhận xóa/chuyển nhân sự ${selectedEmployee.employee_code} (${selectedEmployee.full_name}) sang trạng thái thôi việc?`)) return;
                    const res = await apiJson(`/api/v1/hr-setup/employees/${selectedEmployee.id}`, { method: 'DELETE' });
                    addToast(res.message || `Đã vô hiệu hóa nhân sự ${selectedEmployee.employee_code}.`, 'info');
                    setSelectedEmployee(null);
                    await loadHrAndAdminData(user);
                  }}
                  className="inline-flex items-center gap-1.5 px-3 py-2 rounded-lg border border-red-200 bg-red-50 text-red-700 font-medium hover:bg-red-100"
                >
                  <Trash2 className="w-3.5 h-3.5 text-red-500" />
                  Xóa / Thôi việc
                </button>
              )}
            </div>
          </div>
        )}
      </Drawer>

      {/* Tạo đơn nghỉ Drawer */}
      <Drawer
        open={leaveDrawerOpen}
        onClose={() => setLeaveDrawerOpen(false)}
        title="Tạo đơn nghỉ phép / công tác"
        subtitle={`Phép năm khả dụng: ${meBalAvail.toFixed(1)} ngày`}
        footer={
          <>
            <button onClick={() => setLeaveDrawerOpen(false)} className="px-3.5 py-2 rounded-lg border border-slate-300 text-xs font-medium text-slate-700">Hủy</button>
            <button onClick={handleCreateLeave} className="px-4 py-2 rounded-lg bg-orange-600 text-white text-xs font-medium hover:bg-orange-700">Gửi đơn</button>
          </>
        }
      >
        <div className="space-y-4 text-xs">
          {isMgr && (
            <div>
              <label className="block font-medium text-slate-700 mb-1">Người nghỉ (Chọn NV để Tạo đơn hộ)</label>
              <select value={leaveForm.employee_id} onChange={(e) => setLeaveForm({ ...leaveForm, employee_id: e.target.value })} className="w-full px-3 py-2 border border-slate-300 rounded-lg bg-white">
                <option value="">-- Chính tôi ({user.employee_code}) --</option>
                {employees.filter((e) => e.status === 'active' && e.id !== user.id).map((e) => (
                  <option key={e.id} value={e.id}>{e.employee_code} — {e.full_name}</option>
                ))}
              </select>
            </div>
          )}
          <div>
            <label className="block font-medium text-slate-700 mb-1">Loại nghỉ</label>
            <select value={leaveForm.type} onChange={(e) => setLeaveForm({ ...leaveForm, type: e.target.value })} className="w-full px-3 py-2 border border-slate-300 rounded-lg bg-white text-sm">
              {(leaveTypes.length ? leaveTypes : [{ code: 'AL', name: 'Phép năm' }, { code: 'SL', name: 'Nghỉ ốm' }, { code: 'UL', name: 'Không lương' }, { code: 'BT', name: 'Công tác' }]).map((t) => (
                <option key={t.code} value={t.code}>{t.name} ({t.code})</option>
              ))}
            </select>
          </div>
          <div className="flex gap-2">
            {[
              { id: 'morning', label: 'Buổi sáng (0.5d)', d: 0.5 },
              { id: 'afternoon', label: 'Buổi chiều (0.5d)', d: 0.5 },
              { id: 'full', label: 'Cả ngày (1d)', d: 1.0 },
            ].map((p) => (
              <button
                key={p.id}
                type="button"
                onClick={() => setLeaveForm({ ...leaveForm, day_part: p.id, days: p.d })}
                className={`flex-1 py-2 rounded-lg border font-medium ${leaveForm.day_part === p.id ? 'bg-orange-600 text-white border-orange-600' : 'bg-white text-slate-700 border-slate-300'}`}
              >
                {p.label}
              </button>
            ))}
          </div>
          <div className="grid grid-cols-3 gap-2.5">
            <div><label className="block font-medium text-slate-700 mb-1">Từ ngày</label><input type="date" value={leaveForm.fromDate} onChange={(e) => setLeaveForm({ ...leaveForm, fromDate: e.target.value })} className="w-full px-2 py-2 border border-slate-300 rounded-lg" /></div>
            <div><label className="block font-medium text-slate-700 mb-1">Đến ngày</label><input type="date" value={leaveForm.toDate} onChange={(e) => setLeaveForm({ ...leaveForm, toDate: e.target.value })} className="w-full px-2 py-2 border border-slate-300 rounded-lg" /></div>
            <div><label className="block font-medium text-slate-700 mb-1">Số ngày</label><input type="number" step="0.5" min="0.5" value={leaveForm.days} onChange={(e) => setLeaveForm({ ...leaveForm, days: e.target.value })} className="w-full px-2 py-2 border border-slate-300 rounded-lg" /></div>
          </div>
          {Number(leaveForm.days) >= 3 && (
            <div><label className="block font-medium text-slate-700 mb-1">Người nhận bàn giao (đơn ≥ 3 ngày)</label><input value={leaveForm.handover} onChange={(e) => setLeaveForm({ ...leaveForm, handover: e.target.value })} placeholder="Họ tên người nhận bàn giao..." className="w-full px-3 py-2 border border-slate-300 rounded-lg" /></div>
          )}
          <div className="grid grid-cols-2 gap-2 items-center">
            <label className="flex items-center gap-2 font-medium text-slate-700">
              <input type="checkbox" checked={leaveForm.is_urgent} onChange={(e) => setLeaveForm({ ...leaveForm, is_urgent: e.target.checked })} className="accent-orange-600" />
              Nghỉ khẩn cấp / đột xuất
            </label>
            <input placeholder="Mã chứng từ (SL/PR)" value={leaveForm.doc_reference} onChange={(e) => setLeaveForm({ ...leaveForm, doc_reference: e.target.value })} className="px-2.5 py-2 border border-slate-300 rounded-lg" />
          </div>
          <div>
            <label className="block font-medium text-slate-700 mb-1">Lý do</label>
            <textarea rows={3} value={leaveForm.reason} onChange={(e) => setLeaveForm({ ...leaveForm, reason: e.target.value })} placeholder="Chỉ Quản lý và HR thấy" className="w-full px-3 py-2 border border-slate-300 rounded-lg" />
          </div>
        </div>
      </Drawer>

      {/* Giải trình Drawer */}
      <Drawer
        open={explainDrawerOpen}
        onClose={() => setExplainDrawerOpen(false)}
        title="Giải trình chấm công"
        footer={
          <>
            <button onClick={() => setExplainDrawerOpen(false)} className="px-3.5 py-2 rounded-lg border border-slate-300 text-xs font-medium text-slate-700">Hủy</button>
            <button onClick={handleSubmitExplain} className="px-4 py-2 rounded-lg bg-orange-600 text-white text-xs font-medium hover:bg-orange-700">Gửi giải trình</button>
          </>
        }
      >
        <div className="space-y-4 text-xs">
          <div>
            <label className="block font-medium text-slate-700 mb-1.5">Nguyên nhân</label>
            <div className="flex flex-wrap gap-2">
              {['Quên quét', 'Lỗi máy', 'Đi gặp khách', 'Khác'].map((opt) => (
                <button
                  key={opt}
                  type="button"
                  onClick={() => setExplainForm({ ...explainForm, reason_type: opt })}
                  className={`px-3 py-1.5 rounded-lg border font-medium ${explainForm.reason_type === opt ? 'bg-slate-900 text-white border-slate-900' : 'bg-white text-slate-700 border-slate-300'}`}
                >
                  {opt}
                </button>
              ))}
            </div>
          </div>
          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className="block font-medium text-slate-700 mb-1">Ngày công cần giải trình</label>
              {explainableIssues.length > 0 ? (
                <select
                  value={explainForm.work_date}
                  onChange={(e) => setExplainForm({ ...explainForm, work_date: e.target.value })}
                  className="w-full px-3 py-2 border border-slate-300 rounded-lg bg-white"
                >
                  {explainableIssues.map((it) => (
                    <option key={it.work_date} value={it.work_date}>
                      {formatDateVn(it.work_date)} — {it.label}
                    </option>
                  ))}
                </select>
              ) : (
                <input type="date" value={explainForm.work_date} onChange={(e) => setExplainForm({ ...explainForm, work_date: e.target.value })} className="w-full px-3 py-2 border border-slate-300 rounded-lg" />
              )}
            </div>
            <div><label className="block font-medium text-slate-700 mb-1">Giờ ra đề xuất</label><input type="time" value={explainForm.proposed_out_time} onChange={(e) => setExplainForm({ ...explainForm, proposed_out_time: e.target.value })} className="w-full px-3 py-2 border border-slate-300 rounded-lg" /></div>
          </div>
          <div><label className="block font-medium text-slate-700 mb-1">Ghi chú chi tiết</label><textarea rows={3} value={explainForm.note} onChange={(e) => setExplainForm({ ...explainForm, note: e.target.value })} className="w-full px-3 py-2 border border-slate-300 rounded-lg" /></div>
        </div>
      </Drawer>

      {/* Đăng ký OT Drawer */}
      <Drawer
        open={otDrawerOpen}
        onClose={() => setOtDrawerOpen(false)}
        title="Đăng ký làm thêm giờ (OT)"
        subtitle={`Tháng: ${myOt.month_hours}/${myOt.month_limit}g · Năm: ${myOt.year_hours}/${myOt.year_limit}g`}
        footer={
          <>
            <button onClick={() => setOtDrawerOpen(false)} className="px-3.5 py-2 rounded-lg border border-slate-300 text-xs font-medium text-slate-700">Hủy</button>
            <button
              disabled={myOt.month_hours + Number(otForm.hours) > myOt.month_limit || !otForm.agreed}
              onClick={handleSubmitOt}
              className={`px-4 py-2 rounded-lg text-xs font-medium ${myOt.month_hours + Number(otForm.hours) > myOt.month_limit || !otForm.agreed ? 'bg-slate-200 text-slate-400' : 'bg-orange-600 text-white hover:bg-orange-700'}`}
            >
              Gửi đăng ký OT
            </button>
          </>
        }
      >
        <div className="space-y-4 text-xs">
          <div className="grid grid-cols-2 gap-3">
            <div><label className="block font-medium text-slate-700 mb-1">Ngày OT</label><input type="date" value={otForm.work_date} onChange={(e) => setOtForm({ ...otForm, work_date: e.target.value })} className="w-full px-3 py-2 border border-slate-300 rounded-lg" /></div>
            <div><label className="block font-medium text-slate-700 mb-1">Số giờ</label><input type="number" step="0.5" min="0.5" max="12" value={otForm.hours} onChange={(e) => setOtForm({ ...otForm, hours: e.target.value })} className="w-full px-3 py-2 border border-slate-300 rounded-lg" /></div>
          </div>
          {myOt.month_hours + Number(otForm.hours) > myOt.month_limit && (
            <div className="p-3 rounded-lg bg-red-50 border border-red-200 text-red-700 font-medium">
              Vượt trần {myOt.month_limit} giờ/tháng. Không thể đăng ký!
            </div>
          )}
          <div><label className="block font-medium text-slate-700 mb-1">Công việc thực hiện</label><textarea rows={2} value={otForm.reason} onChange={(e) => setOtForm({ ...otForm, reason: e.target.value })} className="w-full px-3 py-2 border border-slate-300 rounded-lg" /></div>
          <label className="flex items-start gap-2 cursor-pointer text-slate-700">
            <input type="checkbox" checked={otForm.agreed} onChange={(e) => setOtForm({ ...otForm, agreed: e.target.checked })} className="mt-0.5 rounded text-orange-600" />
            <span>Xác nhận đồng ý làm thêm giờ tự nguyện theo BLLĐ.</span>
          </label>
        </div>
      </Drawer>

      {/* Modals */}
      <Modal open={!!rejectModalReq} onClose={() => { setRejectModalReq(null); setRejectReason(''); }} title={`Từ chối ${rejectModalReq?.request_code || ''}`} danger footer={<><button onClick={() => setRejectModalReq(null)} className="px-3.5 py-2 text-xs text-slate-600">Hủy</button><button onClick={handleConfirmReject} className="px-4 py-2 text-xs bg-red-600 text-white rounded-lg">Từ chối</button></>}>
        <textarea rows={3} value={rejectReason} onChange={(e) => setRejectReason(e.target.value)} placeholder="Bắt buộc nhập lý do từ chối..." className="w-full px-3 py-2 border border-slate-300 rounded-lg text-xs" />
      </Modal>

      <Modal open={!!askMoreModalReq} onClose={() => { setAskMoreModalReq(null); setAskMoreNote(''); }} title={`Hỏi thêm ${askMoreModalReq?.request_code || ''}`} footer={<><button onClick={() => setAskMoreModalReq(null)} className="px-3.5 py-2 text-xs text-slate-600">Đóng</button><button onClick={handleConfirmAskMore} className="px-4 py-2 text-xs bg-blue-600 text-white rounded-lg">Gửi câu hỏi &amp; Tạm dừng SLA</button></>}>
        <textarea rows={3} value={askMoreNote} onChange={(e) => setAskMoreNote(e.target.value)} placeholder="Nhập câu hỏi cần nhân viên làm rõ..." className="w-full px-3 py-2 border border-slate-300 rounded-lg text-xs" />
      </Modal>

      <Modal open={!!cancelReqModal} onClose={() => setCancelReqModal(null)} title={`Hủy đơn ${cancelReqModal?.request_code || ''}`} danger footer={<><button onClick={() => setCancelReqModal(null)} className="px-3.5 py-2 text-xs text-slate-600">Giữ đơn</button><button onClick={() => handleCancelLeave(cancelReqModal)} className="px-4 py-2 text-xs bg-red-600 text-white rounded-lg">Xác nhận hủy</button></>}>
        <p className="text-xs text-slate-600">Đơn sẽ bị hủy và số ngày phép tạm giữ được hoàn lại ngay.</p>
      </Modal>

      <Modal open={withdrawModalOpen} onClose={() => setWithdrawModalOpen(false)} title="Rút lại đồng ý sinh trắc học" danger footer={<><button onClick={() => setWithdrawModalOpen(false)} className="px-3.5 py-2 text-xs text-slate-600">Đóng</button><button onClick={async () => { await apiJson('/api/v1/onboarding/consent/revoke', { method: 'POST', body: JSON.stringify({ reason: 'Nhân viên rút đồng ý trên Portal' }) }); setWithdrawModalOpen(false); addToast('Đã xóa vector khuôn mặt và chuyển sang chấm công cổng nội bộ.', 'warning'); await loadSelfData(); }} className="px-4 py-2 text-xs bg-red-600 text-white rounded-lg">Xác nhận rút đồng ý</button></>}>
        <p className="text-xs text-slate-600">Vector khuôn mặt của bạn sẽ bị xóa vĩnh viễn và hệ thống chuyển sang chấm công qua Cổng nội bộ / PIN.</p>
      </Modal>

      <Modal open={addEmpOpen} onClose={() => setAddEmpOpen(false)} title="Thêm nhân viên mới" size="md" footer={<><button onClick={() => setAddEmpOpen(false)} className="px-3.5 py-2 text-xs text-slate-600">Hủy</button><button onClick={async () => { try { await apiJson('/api/v1/hr-setup/employees', { method: 'POST', body: JSON.stringify({ ...neForm, manager_id: neForm.manager_id || null }) }); setAddEmpOpen(false); addToast(`Đã tạo nhân viên ${neForm.employee_code}.`, 'success'); await loadHrAndAdminData(user); } catch (err) { addToast(err.message, 'error'); } }} className="px-4 py-2 text-xs bg-orange-600 text-white rounded-lg">Lưu hồ sơ</button></>}>
        <div className="space-y-2.5 text-xs">
          <div className="grid grid-cols-2 gap-2">
            <input placeholder="Mã NV" value={neForm.employee_code} onChange={(e) => setNeForm({ ...neForm, employee_code: e.target.value })} className="px-3 py-2 border border-slate-300 rounded-lg" />
            <input placeholder="Họ và tên" value={neForm.full_name} onChange={(e) => setNeForm({ ...neForm, full_name: e.target.value })} className="px-3 py-2 border border-slate-300 rounded-lg" />
          </div>
          <input placeholder="Chức danh (VD: Kỹ sư phần mềm)" value={neForm.role_title} onChange={(e) => setNeForm({ ...neForm, role_title: e.target.value })} className="w-full px-3 py-2 border border-slate-300 rounded-lg" />
          <input type="password" placeholder="Mật khẩu Portal" value={neForm.password} onChange={(e) => setNeForm({ ...neForm, password: e.target.value })} className="w-full px-3 py-2 border border-slate-300 rounded-lg" />
          <select value={neForm.department_id} onChange={(e) => setNeForm({ ...neForm, department_id: e.target.value })} className="w-full px-3 py-2 border border-slate-300 rounded-lg bg-white">
            {departments.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
          </select>
          <select value={neForm.manager_id} onChange={(e) => setNeForm({ ...neForm, manager_id: e.target.value })} className="w-full px-3 py-2 border border-slate-300 rounded-lg bg-white">
            <option value="">-- Quản lý trực tiếp --</option>
            {employees.filter((e) => e.status === 'active' && ['manager', 'hr', 'director'].includes(e.role)).map((m) => (
              <option key={m.id} value={m.id}>{m.employee_code} — {m.full_name}</option>
            ))}
          </select>
        </div>
      </Modal>

      <Modal open={deptBalOpen} onClose={() => { setDeptBalOpen(false); setEditingDept(null); }} title="Phòng ban & Quỹ phép" size="lg">
        <div className="space-y-4 text-xs">
          <div className="inline-flex rounded-lg bg-slate-100 p-0.5 font-medium">
            <button
              onClick={() => setDeptModalTab('departments')}
              className={`px-3.5 py-1.5 rounded-md transition-colors ${
                deptModalTab === 'departments' ? 'bg-white text-slate-900 shadow-2xs' : 'text-slate-600 hover:text-slate-900'
              }`}
            >
              Phòng ban ({departments.length})
            </button>
            <button
              onClick={() => setDeptModalTab('balances')}
              className={`px-3.5 py-1.5 rounded-md transition-colors ${
                deptModalTab === 'balances' ? 'bg-white text-slate-900 shadow-2xs' : 'text-slate-600 hover:text-slate-900'
              }`}
            >
              Quỹ phép
            </button>
          </div>

          {deptModalTab === 'departments' && (
            <div className="grid grid-cols-1 md:grid-cols-12 gap-5 min-h-[360px]">
              {/* Cột trái: Danh sách phòng ban & Thêm/Sửa 1 dòng */}
              <div className="md:col-span-5 flex flex-col gap-2.5">
                <div className="flex gap-1.5">
                  <input
                    placeholder="Mã"
                    value={editingDept ? editingDept.code : deptForm.code}
                    onChange={(e) => editingDept ? setEditingDept({ ...editingDept, code: e.target.value }) : setDeptForm({ ...deptForm, code: e.target.value })}
                    className="w-20 px-2.5 py-1.5 border border-slate-300 rounded-lg bg-white uppercase shrink-0"
                  />
                  <input
                    placeholder={editingDept ? 'Tên phòng ban...' : 'Tên phòng mới...'}
                    value={editingDept ? editingDept.name : deptForm.name}
                    onChange={(e) => editingDept ? setEditingDept({ ...editingDept, name: e.target.value }) : setDeptForm({ ...deptForm, name: e.target.value })}
                    className="flex-1 min-w-0 px-2.5 py-1.5 border border-slate-300 rounded-lg bg-white"
                  />
                  <button
                    onClick={async () => {
                      const src = editingDept || deptForm;
                      if (!src.code.trim() || !src.name.trim()) return addToast('Nhập mã và tên phòng ban.', 'error');
                      try {
                        if (editingDept) {
                          await apiJson(`/api/v1/hr-setup/departments/${editingDept.id}`, {
                            method: 'PUT',
                            body: JSON.stringify({ code: editingDept.code.trim(), name: editingDept.name.trim() }),
                          });
                          addToast('Đã cập nhật phòng ban.', 'success');
                          setEditingDept(null);
                        } else {
                          await apiJson('/api/v1/hr-setup/departments', {
                            method: 'POST',
                            body: JSON.stringify({ code: deptForm.code.trim(), name: deptForm.name.trim() }),
                          });
                          setDeptForm({ code: '', name: '' });
                          addToast('Đã thêm phòng ban.', 'success');
                        }
                        await loadHrAndAdminData(user);
                      } catch (err) {
                        addToast(err.message, 'error');
                      }
                    }}
                    className="px-3 py-1.5 bg-orange-600 text-white rounded-lg font-medium hover:bg-orange-700 shrink-0"
                  >
                    {editingDept ? 'Lưu' : '+ Thêm'}
                  </button>
                  {editingDept && (
                    <button onClick={() => setEditingDept(null)} className="px-2 py-1.5 rounded-lg border border-slate-300 text-slate-500 hover:bg-slate-50">
                      <X className="w-3.5 h-3.5" />
                    </button>
                  )}
                </div>

                <div className="divide-y divide-slate-100 border border-slate-200 rounded-xl max-h-72 overflow-y-auto bg-white">
                  {departments.map((d) => {
                    const isSelected = d.id === selectedDeptForMembers;
                    return (
                      <div
                        key={d.id}
                        onClick={() => {
                          setSelectedDeptForMembers(d.id);
                          loadDeptMembers(d.id);
                        }}
                        className={`px-3 py-2.5 cursor-pointer flex items-center justify-between gap-2 transition-colors ${
                          isSelected ? 'bg-orange-50/80' : 'hover:bg-slate-50'
                        }`}
                      >
                        <div className="min-w-0">
                          <div className={`font-medium truncate ${isSelected ? 'text-orange-700' : 'text-slate-900'}`}>{d.name}</div>
                          <div className="text-[11px] text-slate-400 tabular-nums">{d.code} · {d.member_count ?? 0} người</div>
                        </div>
                        <div className="flex items-center gap-1 shrink-0" onClick={(e) => e.stopPropagation()}>
                          <button
                            onClick={() => setEditingDept({ id: d.id, code: d.code, name: d.name })}
                            className="p-1 rounded text-slate-400 hover:text-slate-700 hover:bg-white"
                            title="Sửa"
                          >
                            <Edit2 className="w-3.5 h-3.5" />
                          </button>
                          <button
                            onClick={async () => {
                              if (!confirm(`Xóa phòng ban "${d.name}"?`)) return;
                              try {
                                await apiJson(`/api/v1/hr-setup/departments/${d.id}`, { method: 'DELETE' });
                                addToast(`Đã xóa phòng ban ${d.name}.`, 'info');
                                await loadHrAndAdminData(user);
                              } catch (err) {
                                addToast(err.message, 'error');
                              }
                            }}
                            className="p-1 rounded text-slate-400 hover:text-red-600 hover:bg-red-50"
                            title="Xóa"
                          >
                            <Trash2 className="w-3.5 h-3.5" />
                          </button>
                        </div>
                      </div>
                    );
                  })}
                </div>
              </div>

              {/* Cột phải: Thành viên của phòng ban đang chọn */}
              <div className="md:col-span-7 flex flex-col gap-2.5 border border-slate-200 rounded-xl p-3 bg-slate-50/40">
                <div className="flex items-center justify-between">
                  <span className="font-semibold text-slate-900">
                    {departments.find((d) => d.id === selectedDeptForMembers)?.name || 'Chọn phòng ban'} ({deptMembers.length})
                  </span>
                </div>

                <div className="flex gap-1.5">
                  <select
                    value={newMemberEmpId}
                    onChange={(e) => setNewMemberEmpId(e.target.value)}
                    className="flex-1 min-w-0 px-2.5 py-1.5 border border-slate-300 rounded-lg bg-white"
                  >
                    <option value="">Chọn nhân viên để thêm...</option>
                    {employees
                      .filter((e) => !deptMembers.some((m) => m.id === e.id) && e.status === 'active' && !e.is_system_account)
                      .map((e) => (
                        <option key={e.id} value={e.id}>
                          {e.employee_code} — {e.full_name}
                        </option>
                      ))}
                  </select>
                  <button
                    disabled={!newMemberEmpId || !selectedDeptForMembers}
                    onClick={async () => {
                      if (!newMemberEmpId || !selectedDeptForMembers) return;
                      try {
                        await apiJson(`/api/v1/hr-setup/departments/${selectedDeptForMembers}/members`, {
                          method: 'POST',
                          body: JSON.stringify({ employee_ids: [newMemberEmpId] }),
                        });
                        addToast('Đã thêm vào phòng ban.', 'success');
                        setNewMemberEmpId('');
                        await loadDeptMembers(selectedDeptForMembers);
                        await loadHrAndAdminData(user);
                      } catch (err) {
                        addToast(err.message, 'error');
                      }
                    }}
                    className="px-3 py-1.5 rounded-lg bg-orange-600 text-white font-medium hover:bg-orange-700 disabled:opacity-40 shrink-0"
                  >
                    + Thêm
                  </button>
                </div>

                <div className="flex-1 max-h-60 overflow-y-auto flex flex-wrap content-start gap-1.5 pt-1">
                  {deptMembers.length === 0 ? (
                    <div className="w-full py-8 text-center text-slate-400">Chưa có thành viên.</div>
                  ) : (
                    deptMembers.map((m) => (
                      <div
                        key={m.id}
                        className="inline-flex items-center gap-1.5 pl-2.5 pr-1.5 py-1 rounded-lg bg-white border border-slate-200 text-slate-800 shadow-2xs"
                      >
                        <span className="font-mono text-[11px] text-slate-400">{m.employee_code}</span>
                        <span className="font-medium">{m.full_name}</span>
                        <button
                          onClick={async () => {
                            try {
                              await apiJson(`/api/v1/hr-setup/departments/${selectedDeptForMembers}/members/${m.id}`, {
                                method: 'DELETE',
                              });
                              addToast(`Đã gỡ ${m.employee_code}.`, 'info');
                              await loadDeptMembers(selectedDeptForMembers);
                              await loadHrAndAdminData(user);
                            } catch (err) {
                              addToast(err.message, 'error');
                            }
                          }}
                          className="p-0.5 rounded hover:bg-red-50 text-slate-400 hover:text-red-600"
                          title={`Gỡ ${m.full_name}`}
                        >
                          <X className="w-3.5 h-3.5" />
                        </button>
                      </div>
                    ))
                  )}
                </div>
              </div>
            </div>
          )}

          {deptModalTab === 'balances' && (
            <div className="min-h-[360px] flex flex-col justify-between">
              <div className="space-y-4">
                <div>
                  <label className="text-[11px] font-medium text-slate-600 block mb-1.5">Nhân viên</label>
                  <select
                    value={balForm.employee_id}
                    onChange={(e) => setBalForm({ ...balForm, employee_id: e.target.value })}
                    className="w-full px-3 py-2 border border-slate-300 rounded-lg bg-white"
                  >
                    <option value="">Chọn nhân viên...</option>
                    {employees.filter((e) => e.status === 'active' && !e.is_system_account).map((e) => (
                      <option key={e.id} value={e.id}>{e.employee_code} — {e.full_name} ({e.dept_name})</option>
                    ))}
                  </select>
                </div>
                <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
                  <div>
                    <label className="text-[11px] font-medium text-slate-600 block mb-1.5">Loại phép</label>
                    <select
                      value={balForm.leave_type_code}
                      onChange={(e) => setBalForm({ ...balForm, leave_type_code: e.target.value })}
                      className="w-full px-2.5 py-2 border border-slate-300 rounded-lg bg-white"
                    >
                      <option value="AL">Phép năm</option>
                      <option value="PR">Việc riêng</option>
                    </select>
                  </div>
                  <div>
                    <label className="text-[11px] font-medium text-slate-600 block mb-1.5">Tháng</label>
                    <input
                      type="number"
                      min="1"
                      max="12"
                      value={balForm.month}
                      onChange={(e) => setBalForm({ ...balForm, month: Number(e.target.value) })}
                      className="w-full px-2.5 py-2 border border-slate-300 rounded-lg"
                    />
                  </div>
                  <div>
                    <label className="text-[11px] font-medium text-slate-600 block mb-1.5">Năm</label>
                    <input
                      type="number"
                      value={balForm.year}
                      onChange={(e) => setBalForm({ ...balForm, year: Number(e.target.value) })}
                      className="w-full px-2.5 py-2 border border-slate-300 rounded-lg"
                    />
                  </div>
                  <div>
                    <label className="text-[11px] font-medium text-slate-600 block mb-1.5">Số ngày</label>
                    <input
                      type="number"
                      step="0.5"
                      value={balForm.total_days}
                      onChange={(e) => setBalForm({ ...balForm, total_days: e.target.value })}
                      className="w-full px-2.5 py-2 border border-slate-300 rounded-lg font-semibold"
                    />
                  </div>
                </div>
              </div>
              <div className="pt-4 border-t border-slate-100 flex justify-end">
                <button
                  onClick={async () => {
                    if (!balForm.employee_id) return addToast('Vui lòng chọn nhân viên.', 'warning');
                    try {
                      await apiJson('/api/v1/hr-setup/leave-balances', { method: 'POST', body: JSON.stringify(balForm) });
                      addToast('Đã cập nhật quỹ phép.', 'success');
                      setDeptBalOpen(false);
                      await loadHrAndAdminData(user);
                    } catch (err) {
                      addToast(err.message, 'error');
                    }
                  }}
                  className="px-5 py-2 bg-orange-600 text-white rounded-lg font-medium hover:bg-orange-700"
                >
                  Lưu quỹ phép
                </button>
              </div>
            </div>
          )}
        </div>
      </Modal>

      <Modal open={!!manualPunchEmp} onClose={() => setManualPunchEmp(null)} title={`Chấm tay bổ sung — ${manualPunchEmp?.employee_code || ''}`} footer={<><button onClick={() => setManualPunchEmp(null)} className="px-3 py-1.5 text-xs text-slate-600">Hủy</button><button onClick={async () => { try { await apiJson('/api/v1/attendance/manual', { method: 'POST', body: JSON.stringify({ employee_id: manualPunchEmp.id, work_date: manForm.work_date, shift_id: manForm.shift_id, punch_type: manForm.punch_type, adjusted_time: `${manForm.work_date}T${manForm.time}:00+07:00`, reason: manForm.reason || 'HR bổ sung công tay' }) }); setManualPunchEmp(null); setSelectedEmployee(null); addToast('Đã bổ sung công tay & chạy lại đối chiếu.', 'success'); await loadHrAndAdminData(user); } catch (err) { addToast(err.message, 'error'); } }} className="px-4 py-1.5 text-xs bg-orange-600 text-white rounded-lg">Ghi nhận</button></>}>
        <div className="space-y-2.5 text-xs">
          <div className="grid grid-cols-2 gap-2">
            <input type="date" value={manForm.work_date} onChange={(e) => setManForm({ ...manForm, work_date: e.target.value })} className="px-2.5 py-2 border border-slate-300 rounded-lg" />
            <input type="time" value={manForm.time} onChange={(e) => setManForm({ ...manForm, time: e.target.value })} className="px-2.5 py-2 border border-slate-300 rounded-lg" />
          </div>
          <select value={manForm.punch_type} onChange={(e) => setManForm({ ...manForm, punch_type: e.target.value })} className="w-full px-2.5 py-2 border border-slate-300 rounded-lg bg-white">
            <option value="check_in">Giờ vào (Check-in)</option>
            <option value="check_out">Giờ ra (Check-out)</option>
          </select>
          <select value={manForm.shift_id} onChange={(e) => setManForm({ ...manForm, shift_id: e.target.value })} className="w-full px-2.5 py-2 border border-slate-300 rounded-lg bg-white">
            {shifts.map((s) => <option key={s.id} value={s.id}>{s.code} — {s.name}</option>)}
          </select>
          <input placeholder="Lý do bổ sung..." value={manForm.reason} onChange={(e) => setManForm({ ...manForm, reason: e.target.value })} className="w-full px-3 py-2 border border-slate-300 rounded-lg" />
        </div>
      </Modal>

      <Modal
        open={annModalOpen}
        onClose={() => {
          setAnnModalOpen(false);
          setEditingAnn(null);
        }}
        title={editingAnn ? `Chỉnh sửa thông báo` : 'Gửi thông báo tới nhân viên'}
        size="lg"
      >
        <div className="space-y-4 text-xs">
          <div className="space-y-2.5 p-3.5 rounded-xl border border-slate-200 bg-slate-50/70">
            <input
              placeholder="Tiêu đề thông báo (VD: Lịch họp toàn công ty tháng 12)"
              value={editingAnn ? editingAnn.title : annForm.title}
              onChange={(e) =>
                editingAnn
                  ? setEditingAnn({ ...editingAnn, title: e.target.value })
                  : setAnnForm({ ...annForm, title: e.target.value })
              }
              className="w-full px-3 py-2 border border-slate-300 rounded-lg bg-white"
            />
            <textarea
              rows={3}
              placeholder="Nội dung chi tiết thông báo..."
              value={editingAnn ? editingAnn.content : annForm.content}
              onChange={(e) =>
                editingAnn
                  ? setEditingAnn({ ...editingAnn, content: e.target.value })
                  : setAnnForm({ ...annForm, content: e.target.value })
              }
              className="w-full px-3 py-2 border border-slate-300 rounded-lg bg-white"
            />
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
              <div>
                <label className="block text-[11px] font-medium text-slate-600 mb-1">Ngày sự kiện / áp dụng (tùy chọn)</label>
                <input
                  type="date"
                  value={(editingAnn ? editingAnn.event_date : annForm.event_date) || ''}
                  onChange={(e) =>
                    editingAnn
                      ? setEditingAnn({ ...editingAnn, event_date: e.target.value })
                      : setAnnForm({ ...annForm, event_date: e.target.value })
                  }
                  className="w-full px-2.5 py-1.5 border border-slate-300 rounded-lg bg-white"
                />
              </div>
              <div>
                <label className="block text-[11px] font-medium text-slate-600 mb-1">Đối tượng nhận</label>
                <select
                  value={(editingAnn ? editingAnn.target_department_id : annForm.target_department_id) || ''}
                  onChange={(e) =>
                    editingAnn
                      ? setEditingAnn({ ...editingAnn, target_department_id: e.target.value })
                      : setAnnForm({ ...annForm, target_department_id: e.target.value })
                  }
                  className="w-full px-2.5 py-1.5 border border-slate-300 rounded-lg bg-white"
                >
                  {hasRole(user, 'hr', 'director', 'admin') && <option value="">Toàn công ty</option>}
                  {departments.map((d) => (
                    <option key={d.id} value={d.id}>{d.name}</option>
                  ))}
                </select>
              </div>
            </div>
            <div className="flex justify-end gap-2 pt-1">
              {editingAnn && (
                <button
                  type="button"
                  onClick={() => setEditingAnn(null)}
                  className="px-3 py-1.5 rounded-lg border border-slate-300 bg-white text-slate-600 hover:bg-slate-50"
                >
                  Hủy sửa
                </button>
              )}
              <button
                type="button"
                onClick={async () => {
                  const src = editingAnn || annForm;
                  if (!src.title?.trim() || !src.content?.trim()) {
                    return addToast('Vui lòng nhập đầy đủ tiêu đề và nội dung thông báo.', 'error');
                  }
                  const payload = {
                    title: src.title.trim(),
                    content: src.content.trim(),
                    event_date: src.event_date || null,
                    target_department_id: src.target_department_id || null,
                  };
                  try {
                    if (editingAnn) {
                      await apiJson(`/api/v1/hr-setup/announcements/${editingAnn.id}`, {
                        method: 'PUT',
                        body: JSON.stringify(payload),
                      });
                      addToast('Đã cập nhật thông báo.', 'success');
                      setEditingAnn(null);
                    } else {
                      await apiJson('/api/v1/hr-setup/announcements', {
                        method: 'POST',
                        body: JSON.stringify(payload),
                      });
                      addToast('Đã gửi thông báo tới nhân viên.', 'success');
                      setAnnForm({ title: '', content: '', event_date: '', target_department_id: '' });
                    }
                    await loadAnnouncements();
                    if (!user?.is_system_account) await loadMyCalendar(myCalendar?.year, myCalendar?.month);
                  } catch (err) {
                    addToast(err.message, 'error');
                  }
                }}
                className="px-4 py-1.5 rounded-lg bg-orange-600 text-white font-medium hover:bg-orange-700"
              >
                {editingAnn ? 'Lưu thay đổi' : 'Gửi thông báo'}
              </button>
            </div>
          </div>

          <div className="space-y-2">
            <div className="text-[11px] font-semibold uppercase tracking-wider text-slate-500">
              Thông báo đã đăng ({announcements.length})
            </div>
            <div className="divide-y divide-slate-100 border border-slate-200 rounded-xl max-h-60 overflow-y-auto bg-white">
              {announcements.length === 0 && (
                <div className="p-4 text-center text-slate-400">Chưa có thông báo nào.</div>
              )}
              {announcements.map((a) => {
                const canModify = hasRole(user, 'hr', 'director', 'admin') || a.created_by_id === user.id;
                return (
                  <div key={a.id} className="p-3 flex items-start justify-between gap-3">
                    <div className="min-w-0">
                      <div className="font-semibold text-slate-900">{a.title}</div>
                      <div className="text-slate-600 mt-0.5 line-clamp-2 whitespace-pre-line">{a.content}</div>
                      <div className="text-[11px] text-slate-400 mt-1">
                        {a.created_by_name} · {a.target_department_name}
                        {a.event_date ? ` · Ngày ${formatDateVn(a.event_date)}` : ''}
                      </div>
                    </div>
                    {canModify && (
                      <div className="flex items-center gap-1 shrink-0">
                        <button
                          type="button"
                          onClick={() =>
                            setEditingAnn({
                              id: a.id,
                              title: a.title,
                              content: a.content,
                              event_date: a.event_date || '',
                              target_department_id: a.target_department_id || '',
                            })
                          }
                          className="p-1.5 rounded-md border border-slate-200 text-slate-600 hover:bg-slate-50"
                          title="Sửa"
                        >
                          <Edit2 className="w-3.5 h-3.5" />
                        </button>
                        <button
                          type="button"
                          onClick={async () => {
                            if (!confirm(`Xóa thông báo "${a.title}"?`)) return;
                            try {
                              await apiJson(`/api/v1/hr-setup/announcements/${a.id}`, { method: 'DELETE' });
                              addToast('Đã xóa thông báo.', 'info');
                              await loadAnnouncements();
                              if (!user?.is_system_account) await loadMyCalendar(myCalendar?.year, myCalendar?.month);
                            } catch (err) {
                              addToast(err.message, 'error');
                            }
                          }}
                          className="p-1.5 rounded-md border border-red-200 text-red-600 hover:bg-red-50"
                          title="Xóa"
                        >
                          <Trash2 className="w-3.5 h-3.5" />
                        </button>
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          </div>
        </div>
      </Modal>

      <Modal
        open={!!viewingAnn}
        onClose={() => setViewingAnn(null)}
        title={viewingAnn?.title || 'Chi tiết thông báo'}
        size="md"
        footer={
          <>
            {viewingAnn?.event_date && !user?.is_system_account && (
              <button
                type="button"
                onClick={() => {
                  const [yy, mm] = String(viewingAnn.event_date).split('-').map(Number);
                  setViewingAnn(null);
                  setActiveNav('my_overview');
                  if (yy && mm) loadMyCalendar(yy, mm);
                }}
                className="px-3.5 py-1.5 text-xs rounded-lg border border-orange-200 bg-orange-50 text-orange-700 font-medium hover:bg-orange-100"
              >
                Xem trên Lịch tổng quan
              </button>
            )}
            <button
              type="button"
              onClick={() => setViewingAnn(null)}
              className="px-4 py-1.5 text-xs rounded-lg bg-slate-900 text-white font-medium hover:bg-slate-800"
            >
              Đóng
            </button>
          </>
        }
      >
        {viewingAnn && (
          <div className="space-y-3 text-xs">
            <div className="flex flex-wrap items-center gap-2 text-[11px] text-slate-500">
              <span className="px-2 py-0.5 rounded-md bg-orange-50 text-orange-700 font-medium">
                {viewingAnn.created_by_name} ({ROLE_LABELS_VI[viewingAnn.created_by_role] || 'Quản lý'})
              </span>
              <span className="px-2 py-0.5 rounded-md bg-slate-100 text-slate-700">
                {viewingAnn.target_department_name}
              </span>
              {viewingAnn.event_date && (
                <span className="px-2 py-0.5 rounded-md bg-purple-50 text-purple-700 font-medium tabular-nums">
                  Ngày áp dụng: {formatDateVn(viewingAnn.event_date)}
                </span>
              )}
              <span className="tabular-nums">{formatDateTimeVn(viewingAnn.created_at)}</span>
            </div>
            <div className="p-3.5 rounded-xl bg-slate-50 border border-slate-200 text-sm text-slate-800 whitespace-pre-line leading-relaxed">
              {viewingAnn.content}
            </div>
          </div>
        )}
      </Modal>

      <Modal
        open={!!selectedCalDay}
        onClose={() => setSelectedCalDay(null)}
        title={selectedCalDay ? `Chi tiết ngày ${formatDateVn(selectedCalDay.date)}` : 'Chi tiết ngày'}
        size="md"
        footer={
          <button
            type="button"
            onClick={() => setSelectedCalDay(null)}
            className="px-4 py-1.5 text-xs rounded-lg bg-slate-900 text-white font-medium hover:bg-slate-800"
          >
            Đóng
          </button>
        }
      >
        {selectedCalDay && (() => {
          const dayStatusLabel = {
            on_time: 'Đủ công',
            late: 'Đi muộn / Về sớm',
            leave: 'Nghỉ phép / Công tác',
            holiday: 'Ngày nghỉ lễ',
            missing: 'Thiếu lượt chấm công',
            today: 'Hôm nay',
            weekend: 'Ngày nghỉ cuối tuần',
            future: 'Ngày làm việc sắp tới',
          }[selectedCalDay.status] || selectedCalDay.status;
          const dayAnns = (announcements || []).filter((a) => a.event_date === selectedCalDay.date);
          const fallbackAnns = !dayAnns.length
            ? (myCalendar?.announcements || []).filter((a) => a.date === selectedCalDay.date)
            : [];
          return (
            <div className="space-y-3 text-xs">
              <div className="flex items-center justify-between p-3 rounded-xl bg-slate-50 border border-slate-200">
                <span className="text-slate-500">Trạng thái</span>
                <StatusBadge status={selectedCalDay.status === 'holiday' ? 'approved' : selectedCalDay.status} text={dayStatusLabel} />
              </div>

              {selectedCalDay.is_holiday && (
                <div className="p-3 rounded-xl bg-purple-50 border border-purple-200 space-y-1">
                  <div className="text-[11px] font-semibold uppercase tracking-wider text-purple-700">Lịch nghỉ lễ công ty</div>
                  <div className="text-sm font-semibold text-slate-900">{selectedCalDay.holiday_name}</div>
                  <div className="text-purple-700">{selectedCalDay.holiday_is_paid ? 'Hưởng nguyên lương' : 'Không hưởng lương'}</div>
                </div>
              )}

              {(dayAnns.length > 0 || fallbackAnns.length > 0) && (
                <div className="space-y-2">
                  <div className="text-[11px] font-semibold uppercase tracking-wider text-orange-700">Thông báo trong ngày</div>
                  {dayAnns.map((a) => (
                    <div key={a.id} className="p-3 rounded-xl bg-orange-50/70 border border-orange-200 space-y-1">
                      <div className="text-sm font-semibold text-slate-900">{a.title}</div>
                      <div className="text-[11px] text-slate-500">
                        {a.created_by_name} ({ROLE_LABELS_VI[a.created_by_role] || 'Quản lý'}) · {a.target_department_name}
                      </div>
                      <div className="text-slate-700 whitespace-pre-line pt-1">{a.content}</div>
                    </div>
                  ))}
                  {fallbackAnns.map((a) => (
                    <div key={a.id} className="p-3 rounded-xl bg-orange-50/70 border border-orange-200 space-y-1">
                      <div className="text-sm font-semibold text-slate-900">{a.title}</div>
                      <div className="text-slate-700 whitespace-pre-line pt-1">{a.content}</div>
                    </div>
                  ))}
                </div>
              )}

              <div className="pt-2 border-t border-slate-100 flex flex-wrap gap-2">
                {!myCalendar?.exempt_attendance && (selectedCalDay.status === 'missing' || selectedCalDay.status === 'late') && (
                  <button
                    type="button"
                    onClick={() => {
                      const d = selectedCalDay.date;
                      setSelectedCalDay(null);
                      setExplainForm((f) => ({ ...f, work_date: d }));
                      setExplainDrawerOpen(true);
                    }}
                    className="px-3 py-1.5 rounded-lg bg-amber-600 text-white font-medium hover:bg-amber-700"
                  >
                    Giải trình ngày này
                  </button>
                )}
                {!myCalendar?.exempt_attendance && (
                  <>
                    <button
                      type="button"
                      onClick={() => {
                        const d = selectedCalDay.date;
                        setSelectedCalDay(null);
                        setLeaveForm((f) => ({ ...f, fromDate: d, toDate: d, days: 1.0 }));
                        setLeaveDrawerOpen(true);
                      }}
                      className="px-3 py-1.5 rounded-lg border border-slate-300 bg-white text-slate-700 font-medium hover:bg-slate-50"
                    >
                      + Tạo đơn nghỉ
                    </button>
                    <button
                      type="button"
                      onClick={() => {
                        const d = selectedCalDay.date;
                        setSelectedCalDay(null);
                        setOtForm((f) => ({ ...f, work_date: d }));
                        setOtDrawerOpen(true);
                      }}
                      className="px-3 py-1.5 rounded-lg border border-slate-300 bg-white text-slate-700 font-medium hover:bg-slate-50"
                    >
                      + Đăng ký OT
                    </button>
                  </>
                )}
                {hasRole(user, 'hr', 'director', 'manager', 'admin') && (
                  <button
                    type="button"
                    onClick={() => {
                      const d = selectedCalDay.date;
                      setSelectedCalDay(null);
                      setEditingAnn(null);
                      setAnnForm({ title: '', content: '', event_date: d, target_department_id: '' });
                      setAnnModalOpen(true);
                    }}
                    className="px-3 py-1.5 rounded-lg border border-orange-200 bg-orange-50 text-orange-700 font-medium hover:bg-orange-100"
                  >
                    + Gửi thông báo ngày này
                  </button>
                )}
              </div>
            </div>
          );
        })()}
      </Modal>

      {/* Modal Xem ảnh khuôn mặt & Tự duyệt cảnh báo Camera */}
      <Modal
        open={Boolean(inspectingStranger)}
        onClose={() => setInspectingStranger(null)}
        title="Chi tiết cảnh báo Camera"
        size="md"
        footer={
          inspectingStranger ? (
            <>
              <button
                type="button"
                disabled={strangerBusy}
                onClick={async () => {
                  setStrangerBusy(true);
                  try {
                    await apiJson(`/api/v1/reconciliation/stranger-alerts/${inspectingStranger.id}/resolve`, {
                      method: 'POST',
                      body: JSON.stringify({ action: 'dismiss', note: strangerNote.trim() || 'Người lạ / bỏ qua' }),
                    });
                    addToast('Đã bỏ qua cảnh báo camera.', 'info');
                    setInspectingStranger(null);
                    await loadHrAndAdminData(user);
                  } catch (err) {
                    addToast(err.message, 'error');
                  } finally {
                    setStrangerBusy(false);
                  }
                }}
                className="px-3.5 py-2 rounded-lg border border-slate-300 bg-white text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
              >
                Bỏ qua (Người lạ)
              </button>
              <button
                type="button"
                disabled={strangerBusy || !strangerEmpId}
                onClick={async () => {
                  if (!strangerEmpId) return;
                  setStrangerBusy(true);
                  try {
                    await apiJson(`/api/v1/reconciliation/stranger-alerts/${inspectingStranger.id}/resolve`, {
                      method: 'POST',
                      body: JSON.stringify({
                        action: 'accept',
                        employee_id: strangerEmpId,
                        punch_type: strangerPunchType,
                        note: strangerNote.trim() || 'HR/Quản trị xác nhận từ ảnh Kiosk',
                      }),
                    });
                    addToast('Đã duyệt chấm công từ ảnh camera.', 'success');
                    setInspectingStranger(null);
                    await loadHrAndAdminData(user);
                  } catch (err) {
                    addToast(err.message, 'error');
                  } finally {
                    setStrangerBusy(false);
                  }
                }}
                className="px-4 py-2 rounded-lg bg-orange-600 text-white text-xs font-medium hover:bg-orange-700 disabled:opacity-50"
              >
                {strangerBusy ? 'Đang xử lý...' : 'Duyệt chấm công'}
              </button>
            </>
          ) : null
        }
      >
        {inspectingStranger && (
          <div className="space-y-4 text-xs">
            <div className="rounded-xl overflow-hidden border border-slate-200 bg-slate-100 flex items-center justify-center min-h-[220px]">
              {strangerImgUrl ? (
                <img src={strangerImgUrl} alt="Ảnh khuôn mặt từ Kiosk" className="w-full max-h-[300px] object-contain bg-slate-900" />
              ) : (
                <div className="text-slate-400 py-10">
                  {inspectingStranger.has_snapshot ? 'Đang tải ảnh khuôn mặt...' : 'Không có ảnh lưu cho cảnh báo này'}
                </div>
              )}
            </div>

            <div className="flex items-center justify-between text-slate-600 bg-slate-50 border border-slate-200 rounded-lg px-3 py-2">
              <span>Lý do: <strong className="text-slate-900">{inspectingStranger.reason}</strong></span>
              <span className="tabular-nums">{formatDateTimeVn(inspectingStranger.captured_at)}</span>
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-3 gap-2.5">
              <div className="sm:col-span-2">
                <label className="block font-medium text-slate-700 mb-1">Xác nhận cho nhân viên</label>
                <select
                  value={strangerEmpId}
                  onChange={(e) => setStrangerEmpId(e.target.value)}
                  className="w-full px-3 py-2 border border-slate-300 rounded-lg bg-white text-slate-900"
                >
                  <option value="">-- Chọn nhân viên để duyệt công --</option>
                  {employees
                    .filter((e) => !e.is_system_account && e.status === 'active' && e.id !== user?.id)
                    .map((e) => (
                      <option key={e.id} value={e.id}>
                        {e.employee_code} — {e.full_name} ({e.dept_name})
                      </option>
                    ))}
                </select>
              </div>
              <div>
                <label className="block font-medium text-slate-700 mb-1">Loại lượt</label>
                <select
                  value={strangerPunchType}
                  onChange={(e) => setStrangerPunchType(e.target.value)}
                  className="w-full px-3 py-2 border border-slate-300 rounded-lg bg-white text-slate-900"
                >
                  <option value="check_in">Giờ vào</option>
                  <option value="check_out">Giờ ra</option>
                </select>
              </div>
            </div>

            <div>
              <label className="block font-medium text-slate-700 mb-1">Ghi chú</label>
              <input
                value={strangerNote}
                onChange={(e) => setStrangerNote(e.target.value)}
                placeholder="VD: Ảnh ngược sáng, xác nhận đúng nhân viên..."
                className="w-full px-3 py-2 border border-slate-300 rounded-lg"
              />
            </div>
          </div>
        )}
      </Modal>

      <ToastContainer toasts={toasts} onDismiss={(id) => setToasts((p) => p.filter((x) => x.id !== id))} />
    </div>
  );
}
