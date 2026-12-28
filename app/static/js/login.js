/* ============================================================
   SE-QA 登录页逻辑（login.js）
   流程：填账号密码 → 调 POST /api/v1/auth/login → 存 token → 跳 console.html
   说明：角色分段按钮只做视觉提示，真正的角色以后端返回为准。
   ============================================================ */

(function () {
  const form = document.getElementById("login-form");
  const userInput = document.getElementById("username");
  const pwdInput = document.getElementById("password");
  const errBox = document.getElementById("login-error");
  const btn = document.getElementById("login-btn");
  const remember = document.getElementById("remember");
  const roleSeg = document.getElementById("role-seg");

  let pickedRole = "学生";

  // ---- 角色分段切换 ----
  roleSeg.addEventListener("click", (e) => {
    const target = e.target.closest("button[data-role]");
    if (!target) return;
    roleSeg.querySelectorAll("button").forEach((b) => b.classList.remove("active"));
    target.classList.add("active");
    pickedRole = target.dataset.role;
  });

  // ---- 密码显示/隐藏 ----
  document.getElementById("toggle-pwd").addEventListener("click", () => {
    const isPwd = pwdInput.type === "password";
    pwdInput.type = isPwd ? "text" : "password";
    document.getElementById("toggle-pwd").textContent = isPwd ? "🙈" : "👁";
  });

  // ---- 已登录则直接进控制台 ----
  if (Auth.token()) {
    location.replace("console.html");
    return;
  }

  // ---- 记住上次账号 ----
  const lastUser = localStorage.getItem("seqa_last_user");
  if (lastUser) {
    userInput.value = lastUser;
    remember.checked = true;
  }

  function showError(msg) {
    errBox.textContent = msg || "";
  }

  // ---- 提交登录 ----
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    showError("");

    const username = userInput.value.trim();
    const password = pwdInput.value;
    if (!username) return showError("请输入账号");
    if (!password) return showError("请输入密码");

    btn.disabled = true;
    btn.textContent = "登录中…";
    try {
      const data = await api("/auth/login", { method: "POST", body: { username, password } });
      // data = { access_token, token_type, expires_in, user }
      const roleText = (data.user && data.user.role) || "";
      if (pickedRole && roleText && roleText !== pickedRole) {
        // 不阻断登录，只提示：设计稿上只是“入口提示”，真实权限看后端
        UI.toast(`该账号实际角色为「${roleText}」，已按真实角色进入`, "");
      }
      Auth.save(data.access_token, data.user);
      localStorage.setItem("seqa_last_user", remember.checked ? username : "");
      location.replace("console.html");
    } catch (err) {
      showError(err.message || "登录失败，请重试");
    } finally {
      btn.disabled = false;
      btn.textContent = "登 录";
    }
  });
})();
