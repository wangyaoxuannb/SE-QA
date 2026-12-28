/* ============================================================
   SE-QA 前端公共脚本（api.js）
   作用：登录态管理 + 统一请求封装 + SSE 流式问答读取 + 小工具函数。
   说明：不使用任何第三方库；SSE 用 fetch + ReadableStream 实现，
        这样可以把 JWT 放在 Authorization 头里（EventSource 做不到）。
   ============================================================ */

const API_BASE = "/api/v1";

/* ---------------- 登录态 ---------------- */
const Auth = {
  KEY: "seqa_auth",

  /** 保存登录结果（token + 用户信息） */
  save(token, user) {
    localStorage.setItem(this.KEY, JSON.stringify({ token, user }));
  },

  /** 读取登录态，没有则返回 null */
  get() {
    try {
      const raw = localStorage.getItem(this.KEY);
      return raw ? JSON.parse(raw) : null;
    } catch (e) {
      return null;
    }
  },

  /** 取 token */
  token() {
    const info = this.get();
    return info ? info.token : "";
  },

  /** 取当前用户 */
  user() {
    const info = this.get();
    return info ? info.user : null;
  },

  /** 清空登录态 */
  clear() {
    localStorage.removeItem(this.KEY);
  },

  /** 页面守卫：没登录就回登录页 */
  require() {
    if (!this.token()) {
      location.replace("index.html");
      return false;
    }
    return true;
  }
};

/* ---------------- 统一请求 ---------------- */
/**
 * 调后端接口，自动带 token、自动解 ApiResponse。
 * @param {string} path  例如 "/chat"、"/knowledge/units"
 * @param {object} opts  { method, body, raw }
 * @returns {Promise<any>} 成功返回 data 字段，失败抛 Error
 */
async function api(path, opts = {}) {
  const { method = "GET", body, raw = false } = opts;
  const headers = {};
  const token = Auth.token();
  if (token) headers["Authorization"] = `Bearer ${token}`;

  let payload;
  if (body instanceof FormData) {
    payload = body;
  } else if (body !== undefined) {
    headers["Content-Type"] = "application/json";
    payload = JSON.stringify(body);
  }

  const resp = await fetch(`${API_BASE}${path}`, { method, headers, body: payload });

  // 401：令牌过期或被停用，回登录页
  if (resp.status === 401) {
    Auth.clear();
    location.replace("index.html");
    throw new Error("登录已失效，请重新登录");
  }

  let json = null;
  try {
    json = await resp.json();
  } catch (e) {
    json = null;
  }

  if (!resp.ok) {
    const msg =
      (json && (json.message || (json.detail && json.detail.message) || json.detail)) ||
      `请求失败（HTTP ${resp.status}）`;
    throw new Error(typeof msg === "string" ? msg : JSON.stringify(msg));
  }

  if (raw) return json;
  return json && Object.prototype.hasOwnProperty.call(json, "data") ? json.data : json;
}

/* ---------------- SSE 流式问答 ---------------- */
/**
 * 流式提问。
 * @param {object} params { question, sessionId }
 * @param {object} handlers { onToken, onCitation, onDone, onError }
 */
async function streamChat(params, handlers = {}) {
  const resp = await fetch(`${API_BASE}/chat`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${Auth.token()}`
    },
    body: JSON.stringify({
      question: params.question,
      session_id: params.sessionId || null,
      stream: true
    })
  });

  if (!resp.ok) {
    let msg = `提问失败（HTTP ${resp.status}）`;
    try {
      const json = await resp.json();
      msg = json.message || (json.detail && json.detail.message) || msg;
    } catch (e) { /* 忽略解析失败 */ }
    if (handlers.onError) handlers.onError(new Error(msg));
    return;
  }

  const reader = resp.body.getReader();
  const decoder = new TextDecoder("utf-8");
  let buffer = "";

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });

    // SSE 以空行分隔事件块
    const blocks = buffer.split("\n\n");
    buffer = blocks.pop() || "";

    for (const block of blocks) {
      let event = "message";
      let data = "";
      for (const line of block.split("\n")) {
        if (line.startsWith("event:")) event = line.slice(6).trim();
        else if (line.startsWith("data:")) data += line.slice(5).trim();
      }
      if (!data) continue;

      let parsed = data;
      try {
        parsed = JSON.parse(data);
      } catch (e) { /* token 事件就是纯文本，解析失败属正常 */ }

      if (event === "token" && handlers.onToken) handlers.onToken(parsed);
      else if (event === "citation" && handlers.onCitation) handlers.onCitation(parsed);
      else if (event === "done" && handlers.onDone) handlers.onDone(parsed);
      else if (event === "error" && handlers.onError) handlers.onError(new Error(String(parsed)));
    }
  }
}

/* ---------------- 小工具 ---------------- */
const UI = {
  /** HTML 转义，防止答案里的尖括号被当成标签 */
  esc(text) {
    return String(text == null ? "" : text)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  },

  /** 把后端答案里的 ${c1} 占位符换成上标角标 */
  renderAnswer(text) {
    let html = this.esc(text);
    html = html.replace(/\$\{c(\d+)\}/g, '<sup class="cite-ref" title="引用第 $1 条来源">[$1]</sup>');
    return html.replace(/\n/g, "<br/>");
  },

  /** 时间：ISO → 2026-12-28 22:10 */
  time(iso) {
    if (!iso) return "-";
    const d = new Date(iso);
    if (isNaN(d.getTime())) return String(iso);
    const pad = (n) => String(n).padStart(2, "0");
    return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
  },

  /** 顶部提示条 */
  toast(message, type = "") {
    let el = document.getElementById("seqa-toast");
    if (!el) {
      el = document.createElement("div");
      el.id = "seqa-toast";
      el.className = "toast";
      document.body.appendChild(el);
    }
    el.textContent = message;
    el.className = `toast show ${type}`.trim();
    clearTimeout(el._timer);
    el._timer = setTimeout(() => { el.className = "toast"; }, 2600);
  }
};
