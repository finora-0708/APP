import axios from "axios";

const api = axios.create({
  baseURL: import.meta.env.VITE_API_URL || "/api/v1",
  headers: { "Content-Type": "application/json" },
});

export const getStats = () => api.get("/admin/stats").then((r) => r.data);
export const getTelegramStatus = () =>
  api.get("/telegram/status").then((r) => r.data);
export const startLogin = (phone) =>
  api.post("/telegram/login/start", { phone }).then((r) => r.data);
export const submitOtp = (phone, code) =>
  api.post("/telegram/login/otp", { phone, code }).then((r) => r.data);
export const submit2fa = (phone, password) =>
  api.post("/telegram/login/2fa", { phone, password }).then((r) => r.data);
export const disconnectTelegram = () =>
  api.post("/telegram/disconnect").then((r) => r.data);
export const getPlans = () => api.get("/billing/plans").then((r) => r.data);
export const getPendingPayments = () =>
  api.get("/billing/payments/pending").then((r) => r.data);
export const approvePayment = (id, adminTelegramId, notes) =>
  api
    .post(`/billing/payments/${id}/approve`, {
      admin_telegram_id: adminTelegramId,
      notes,
    })
    .then((r) => r.data);
export const rejectPayment = (id, adminTelegramId, notes) =>
  api
    .post(`/billing/payments/${id}/reject`, {
      admin_telegram_id: adminTelegramId,
      notes,
    })
    .then((r) => r.data);
export const runAutomationBatch = (limit = 20) =>
  api.post("/automation/run-batch", { limit }).then((r) => r.data);
export const getChannels = () =>
  api.get("/automation/channels").then((r) => r.data);
export const getDialogs = () =>
  api.get("/automation/dialogs").then((r) => r.data);
export const saveChannels = (body) =>
  api.post("/automation/channels", body).then((r) => r.data);

export default api;
export const getBatchStatus = () =>
  api.get("/automation/batch-status").then((r) => r.data);
export const checkStorage = () =>
  api.get("/automation/check-storage").then((r) => r.data);
export const makeBotAdmin = () =>
  api.post("/automation/make-bot-admin").then((r) => r.data);
export const watchStart = () =>
  api.post("/automation/watch/start").then((r) => r.data);
export const watchStop = () =>
  api.post("/automation/watch/stop").then((r) => r.data);
export const getForceJoin = () =>
  api.get("/automation/force-join").then((r) => r.data);
export const addForceJoin = (body) =>
  api.post("/automation/force-join", body).then((r) => r.data);
export const deleteForceJoin = (id) =>
  api.delete(`/automation/force-join/${id}`).then((r) => r.data);
export const forceJoinMakeAdmin = () =>
  api.post("/automation/force-join/make-admin").then((r) => r.data);
export const getLinks = () =>
  api.get("/automation/links").then((r) => r.data);

export const botApi = {
  getConfig: () => api.get("/bot-admin/config").then((r) => r.data),
  saveConfig: (values) => api.put("/bot-admin/config", { values }).then((r) => r.data),
  getMessages: () => api.get("/bot-admin/messages").then((r) => r.data),
  saveMessage: (key, text) => api.put(`/bot-admin/messages/${key}`, { text }).then((r) => r.data),
  getPlans: () => api.get("/bot-admin/plans").then((r) => r.data),
  createPlan: (b) => api.post("/bot-admin/plans", b).then((r) => r.data),
  updatePlan: (id, b) => api.put(`/bot-admin/plans/${id}`, b).then((r) => r.data),
  deletePlan: (id) => api.delete(`/bot-admin/plans/${id}`).then((r) => r.data),
  getUsers: (q = "") => api.get("/bot-admin/users", { params: { q } }).then((r) => r.data),
  updateUser: (id, b) => api.put(`/bot-admin/users/${id}`, b).then((r) => r.data),
};

// FormData must not be sent with the default JSON content type (the browser sets the multipart one)
const MULTIPART = { "Content-Type": "multipart/form-data" };

// FastAPI error details can be a list of objects: always turn them into text for the screen
export const errText = (e) => {
  const d = e?.response?.data?.detail;
  if (!d) return e?.message || "Something went wrong";
  if (typeof d === "string") return d;
  if (Array.isArray(d)) return d.map((x) => x?.msg || JSON.stringify(x)).join("; ");
  return JSON.stringify(d);
};

export const uploadSourceImage = (id, file) => {
  const fd = new FormData();
  fd.append("file", file);
  return api.post(`/automation/source-image/${id}`, fd, { headers: MULTIPART }).then((r) => r.data);
};
export const deleteSourceImage = (id) =>
  api.delete(`/automation/source-image/${id}`).then((r) => r.data);
export const sourceImageUrl = (id) =>
  `${api.defaults.baseURL || ""}/automation/source-image/${id}?t=${Date.now()}`;

export const getSkipImages = () => api.get("/automation/skip-images").then((r) => r.data);
export const addSkipImage = (file, name) => {
  const fd = new FormData();
  fd.append("file", file);
  return api.post("/automation/skip-images", fd, { params: { name }, headers: MULTIPART }).then((r) => r.data);
};
export const deleteSkipImage = (id) => api.delete(`/automation/skip-images/${id}`).then((r) => r.data);
export const skipImageThumb = (id) => `${api.defaults.baseURL || ""}/automation/skip-images/${id}/thumb`;
