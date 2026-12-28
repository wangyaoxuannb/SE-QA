/* ============================================================
   SE-QA 主控制台逻辑（console.js）
   ------------------------------------------------------------
   设计原则：界面上的每个按钮都必须对应后端真实存在的接口，
   不做“点了没反应”的装饰性功能。

   路由（地址栏 hash）：
     #/chat       智能问答      POST /chat(SSE) + /messages/{id}/feedback
     #/sessions   历史会话      GET/DELETE /sessions、POST /sessions、GET /sessions/{id}/messages
     #/quiz       在线测评      GET /assessment/questions、POST /assessment/submit
     #/dashboard  学情看板      GET /assessment/dashboard、/mastery、/wrong
     #/documents  我的文档      GET/POST/PATCH/DELETE /documents、/{id}/task、/{id}/reindex
     #/review     知识单元审核  GET /knowledge/units、POST /units/review|state|publish|submit、/units/rollback
     #/answers    答卷批改      GET /assessment/pending、POST /assessment/{id}/grade、POST /assessment/auto-grade
     #/kg         知识图谱      GET /kg/subgraph、/kg/nodes/{id}、/kg/neighbors、POST /kg/build
     #/users      用户与角色    GET/POST /users、GET /users/stats、PATCH /users/{id}、/{id}/reset-password
   ============================================================ */

(function () {
  if (!Auth.require()) return;

  const me = Auth.user() || { username: "", display_name: "", role: "学生" };
  const role = me.role || "学生";
  const isTeacher = ["教师", "助教", "管理员"].includes(role);
  const isAdmin = role === "管理员";

  /* ---------------- 左侧菜单（只列真实存在的功能） ---------------- */
  const MENUS = [
    { key: "chat", label: "智能问答", ico: "💡" },
    { key: "sessions", label: "历史会话", ico: "🗂" },
    { key: "quiz", label: "在线测评", ico: "📝" },
    { key: "dashboard", label: "学情看板", ico: "📊" },
    { key: "documents", label: "课件资料", ico: "📁" },
    { key: "review", label: "知识单元审核", ico: "✅", need: "teacher" },
    { key: "answers", label: "答卷批改", ico: "🧾", need: "teacher" },
    { key: "kg", label: "知识图谱", ico: "🕸", need: "teacher" },
    { key: "users", label: "用户与角色管理", ico: "👥", need: "admin" }
  ];

  const TITLES = {
    chat: "智能问答",
    sessions: "历史会话",
    quiz: "在线测评",
    dashboard: "学情看板",
    documents: "课件资料",
    review: "知识单元审核",
    answers: "答卷批改",
    kg: "知识图谱",
    users: "用户与角色管理"
  };

  const view = document.getElementById("view");

  /** 当前角色能看到哪些菜单 */
  function visibleMenus() {
    return MENUS.filter((m) => {
      if (m.need === "teacher") return isTeacher;
      if (m.need === "admin") return isAdmin;
      return true;
    });
  }

  /* ---------------- 顶部用户信息 ---------------- */
  function paintUser() {
    const name = me.display_name || me.username || "未登录";
    const initial = (name || "学").slice(0, 1);
    document.getElementById("user-name").textContent = name;
    document.getElementById("user-role").textContent = `${role}${me.dept ? " · " + me.dept : ""}`;
    document.getElementById("user-avatar").textContent = initial;
    document.getElementById("top-avatar").textContent = initial;
  }

  /* ---------------- 左侧导航 ---------------- */
  function paintNav(activeKey) {
    const nav = document.getElementById("nav");
    nav.innerHTML =
      `<div class="nav-group"><div class="nav-group-title">工作台</div>` +
      visibleMenus()
        .map(
          (m) => `
        <div class="nav-item ${m.key === activeKey ? "active" : ""}" data-key="${m.key}">
          <span class="ico">${m.ico}</span><span>${m.label}</span>
        </div>`
        )
        .join("") +
      `</div>`;
    nav.querySelectorAll(".nav-item").forEach((el) => {
      el.addEventListener("click", () => (location.hash = `#/${el.dataset.key}`));
    });
  }

  /* ---------------- 通用小工具 ---------------- */
  const STATE_TAG = {
    候选: '<span class="tag tag-orange">候选（待提交）</span>',
    待审核: '<span class="tag tag-orange">待审核</span>',
    已发布: '<span class="tag tag-green">已发布</span>',
    已失效: '<span class="tag tag-gray">已失效</span>',
    归档: '<span class="tag tag-gray">归档</span>'
  };

  const ROLE_TAG = {
    学生: '<span class="tag tag-green">学生</span>',
    教师: '<span class="tag tag-blue">教师</span>',
    助教: '<span class="tag tag-orange">助教</span>',
    管理员: '<span class="tag tag-blue">管理员</span>'
  };

  /** 分页控件 HTML（meta 来自后端 Page.meta） */
  function pagerHtml(meta) {
    const page = (meta && meta.page) || 1;
    const pages = (meta && meta.pages) || 0;
    const box = (inner) => `<div class="pager"><span class="info">共 ${(meta && meta.total) || 0} 条</span>${inner}</div>`;
    if (pages <= 1) return box("");
    const btns = [`<button ${page <= 1 ? "disabled" : ""} data-page="${page - 1}">上一页</button>`];
    for (let i = 1; i <= pages; i++) {
      if (i === 1 || i === pages || Math.abs(i - page) <= 1) {
        btns.push(`<button class="${i === page ? "active" : ""}" data-page="${i}">${i}</button>`);
      } else if (Math.abs(i - page) === 2) {
        btns.push(`<span class="muted">…</span>`);
      }
    }
    btns.push(`<button ${page >= pages ? "disabled" : ""} data-page="${page + 1}">下一页</button>`);
    return box(btns.join(""));
  }

  /** 通用弹窗：传 HTML 内容，返回 {mask, close} */
  function openModal(title, bodyHtml, footHtml) {
    const mask = document.createElement("div");
    mask.className = "modal-mask";
    mask.innerHTML = `<div class="modal"><h3>${title}</h3>${bodyHtml}<div class="modal-foot">${footHtml || ""}</div></div>`;
    document.body.appendChild(mask);
    mask.addEventListener("click", (e) => {
      if (e.target === mask) mask.remove();
    });
    return mask;
  }

  /**
   * 打开/下载课件原件（GET /api/v1/documents/{id}/file）
   * 为什么不能直接 window.open：这个接口要 Bearer token，浏览器新标签不会自带请求头，
   * 所以先用 fetch 带 token 取回二进制，再转成 blob URL 打开。
   */
  async function openOriginal(documentId, pageNo, download) {
    try {
      // download 时带 source=true：PPT 类文档优先下原件（.pptx），没有原件时后端自动退回 PDF
      const resp = await fetch(
        `/api/v1/documents/${documentId}/file${download ? "?download=true&source=true" : ""}`,
        { headers: { Authorization: `Bearer ${Auth.token()}` } }
      );
      if (!resp.ok) {
        let msg = `HTTP ${resp.status}`;
        try {
          const j = await resp.json();
          msg = j.detail || j.message || msg;
        } catch (e) {
          /* 非 JSON 错误体，保持原样 */
        }
        throw new Error(msg);
      }
      const blob = await resp.blob();
      const url = URL.createObjectURL(blob);
      if (download) {
        // 下载：造一个临时 <a download> 点一下，再释放
        const a = document.createElement("a");
        a.href = url;
        a.download = `课件-${documentId}`;
        document.body.appendChild(a);
        a.click();
        a.remove();
      } else {
        // 预览：PDF 支持 #page=N 直达引用页；其他类型浏览器会自己处理
        window.open(url + (Number(pageNo) > 0 ? `#page=${Number(pageNo)}` : ""), "_blank");
      }
      setTimeout(() => URL.revokeObjectURL(url), 30000);
    } catch (err) {
      UI.toast(err.message || "打开原文失败", "error");
    }
  }

  /* ==========================================================
     页面一：智能问答
     接口：POST /chat（SSE） + POST /messages/{id}/feedback
     ========================================================== */
  const chatState = { sessionId: null, citations: [], streaming: false, messageId: null };

  function pageChat(sessionId) {
    chatState.sessionId = sessionId || null;
    chatState.citations = [];
    chatState.streaming = false;
    chatState.messageId = null;

    view.innerHTML = `
      <div class="chat-layout">
        <section class="chat-main">
          <div class="chat-toolbar">
            <span class="kicker">软件工程 · 课程知识库</span>
            <button class="pill" data-q="软件测试的目的是什么？">软件测试目的</button>
            <button class="pill" data-q="黑盒测试与白盒测试有什么区别？">黑盒/白盒区别</button>
            <button class="pill" data-q="等价类划分怎么用？">等价类划分</button>
            <div class="spacer"></div>
            <button class="btn btn-sm" id="btn-new-session">＋ 新会话</button>
          </div>

          <div class="chat-scroll" id="chat-scroll"></div>

          <div class="chat-quick">
            <button class="pill" data-q="什么是回归测试？">回归测试</button>
            <button class="pill" data-q="单元测试和集成测试的区别？">单元/集成测试</button>
            <button class="pill" data-q="软件工程课程考核方式是什么？">考核方式</button>
          </div>

          <div class="chat-input-card">
            <textarea class="chat-input" id="chat-input" rows="1"
              placeholder="请输入课程相关问题（1~500 字），答案会附带课件页码引用"></textarea>
            <button class="btn btn-primary" id="btn-send">发送</button>
          </div>
        </section>

        <aside class="cite-panel">
          <div class="cite-panel-head"><b>引用来源</b><span class="dots">···</span></div>
          <div class="cite-list" id="cite-list">
            <div class="empty">提问后这里显示答案引用的课件片段</div>
          </div>
        </aside>
      </div>`;

    const scroll = document.getElementById("chat-scroll");
    const input = document.getElementById("chat-input");

    scroll.innerHTML = `
      <div class="msg-row">
        <div class="msg-avatar">🤖</div>
        <div class="bubble">
          你好，我是《软件工程》课程知识库助手。答案只从课程课件里检索，
          每条结论都标注页码与原文引用；课件里找不到依据时我会直接说明“证据不足”，不会编造。
        </div>
      </div>`;

    document.querySelectorAll(".pill[data-q]").forEach((btn) => {
      btn.addEventListener("click", () => sendQuestion(btn.dataset.q));
    });
    document.getElementById("btn-send").addEventListener("click", () => sendQuestion(input.value));
    input.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.shiftKey) {
        e.preventDefault();
        sendQuestion(input.value);
      }
    });
    input.addEventListener("input", () => {
      input.style.height = "auto";
      input.style.height = Math.min(input.scrollHeight, 120) + "px";
    });
    document.getElementById("btn-new-session").addEventListener("click", () => pageChat(null));

    if (chatState.sessionId) loadHistory(chatState.sessionId);
    else input.focus();
  }

  /** 拉取某会话的历史消息（GET /sessions/{id}/messages） */
  async function loadHistory(sessionId) {
    try {
      const list = await api(`/sessions/${sessionId}/messages`);
      document.getElementById("chat-scroll").innerHTML = "";
      (list || []).forEach((msg) => {
        const isUser = msg.role === "用户" || msg.role === "user" || msg.role === "user".toUpperCase();
        const item = appendBubble(msg.content || "", isUser);
        // 助手消息：把历史引用取出来展示，并允许点反馈
        if (!isUser) attachAssistantFooter(item.bubble, msg);
      });
    } catch (err) {
      UI.toast(err.message, "error");
    }
  }

  /** 追加一条气泡，返回 {row, bubble} */
  function appendBubble(content, isUser) {
    const scroll = document.getElementById("chat-scroll");
    const row = document.createElement("div");
    row.className = `msg-row ${isUser ? "me" : ""}`;
    row.innerHTML = `<div class="msg-avatar">${isUser ? "我" : "🤖"}</div><div class="bubble"></div>`;
    const bubble = row.querySelector(".bubble");
    if (isUser) bubble.textContent = content;
    else bubble.innerHTML = UI.renderAnswer(content);
    scroll.appendChild(row);
    scroll.scrollTop = scroll.scrollHeight;
    return { row, bubble };
  }

  /** 给助手气泡补上“引用 N 条 / 有用 / 无用”这行（都对应真实接口） */
  function attachAssistantFooter(bubble, info) {
    const messageId = info && info.id ? info.id : null;
    if (!messageId) return;
    const line = document.createElement("div");
    line.className = "decision-line";
    line.innerHTML = `
      <span>${info.citations_count ? "引用 " + info.citations_count + " 条" : ""}</span>
      <span class="fb-group">
        <button class="link-btn" data-fb="1">👍 有用</button>
        <button class="link-btn" data-fb="-1">👎 无用</button>
      </span>`;
    line.querySelectorAll("[data-fb]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        try {
          await api(`/messages/${messageId}/feedback`, { method: "POST", body: { value: Number(btn.dataset.fb) } });
          UI.toast("感谢反馈，已记录", "success");
          line.querySelectorAll("[data-fb]").forEach((b) => (b.disabled = true));
        } catch (err) {
          UI.toast(err.message, "error");
        }
      });
    });
    bubble.appendChild(line);
  }

  /** 渲染右侧引用来源（数据来自 SSE citation 事件 / AskResult.citations） */
  function renderCitations(citations) {
    const box = document.getElementById("cite-list");
    if (!box) return;
    if (!citations || citations.length === 0) {
      box.innerHTML = `<div class="empty">本题没有引用课件片段（证据不足时后端会拒答）</div>`;
      return;
    }
    box.innerHTML = citations
      .map(
        (c) => `
      <div class="cite-card">
        <h4><span class="idx">[${c.index}]</span>${UI.esc(c.document_title || "课程课件")}</h4>
        <div class="quote">${UI.esc(c.quote || c.unit_name || "（无片段摘录）")}</div>
        <div class="foot">
          <span>${UI.esc(c.unit_name || "")}${c.page_no ? " · 第 " + c.page_no + " 页" : ""}</span>
          <a href="javascript:void(0)" class="locate" data-cid="${c.citation_id}">查看原文</a>
        </div>
      </div>`
      )
      .join("");

    // 查看原文 → GET /citations/{id}（定位信息）+ /citations/{id}/detail（原文片段）
    box.querySelectorAll(".locate").forEach((a) => {
      a.addEventListener("click", async () => {
        try {
          const [loc, detail] = await Promise.all([
            api(`/citations/${a.dataset.cid}`),
            api(`/citations/${a.dataset.cid}/detail`)
          ]);
          const modal = openModal(
            "原文定位",
            `<div class="kv">
              <div><b>文档</b><span>${UI.esc(loc.document_title || "-")}</span></div>
              <div><b>章节</b><span>${UI.esc(loc.chapter || "-")}</span></div>
              <div><b>页码</b><span>${loc.page_no || "-"}</span></div>
              <div><b>锚点</b><span>${UI.esc(loc.anchor || "-")}</span></div>
            </div>
            <div class="detail-box" style="margin-top:12px"><h5>引用原文</h5><p>${UI.esc((detail && detail.quote) || "-")}</p></div>`,
            `<button class="btn btn-primary" data-open-doc>打开原文 PDF${loc.page_no ? `（第 ${loc.page_no} 页）` : ""}</button>
             <button class="btn" data-close>关闭</button>`
          );
          modal.querySelector("[data-close]").addEventListener("click", (e) => e.target.closest(".modal-mask").remove());
          modal.querySelector("[data-open-doc]").addEventListener("click", () => openOriginal(loc.document_id, loc.page_no));
        } catch (err) {
          UI.toast(err.message, "error");
        }
      });
    });
  }

  /** 发送问题：走 SSE 流式接口 POST /chat */
  async function sendQuestion(question) {
    const text = (question || "").trim();
    if (!text || chatState.streaming) return;
    if (text.length > 500) return UI.toast("问题最多 500 字", "error");

    const input = document.getElementById("chat-input");
    if (input) {
      input.value = "";
      input.style.height = "auto";
    }
    chatState.streaming = true;
    chatState.citations = [];
    appendBubble(text, true);
    const { bubble } = appendBubble("", false);
    bubble.textContent = "正在检索课件…";

    const btnSend = document.getElementById("btn-send");
    if (btnSend) btnSend.disabled = true;

    let answer = "";
    try {
      await streamChat(
        { question: text, sessionId: chatState.sessionId },
        {
          onToken(tok) {
            answer += typeof tok === "string" ? tok : tok && tok.text ? tok.text : "";
            bubble.innerHTML = UI.renderAnswer(answer);
            const box = document.getElementById("chat-scroll");
            if (box) box.scrollTop = box.scrollHeight;
          },
          onCitation(c) {
            chatState.citations.push(c);
            renderCitations(chatState.citations);
          },
          onDone(result) {
            if (result && result.session_id) chatState.sessionId = result.session_id;
            if (result && Array.isArray(result.citations)) {
              chatState.citations = result.citations;
              renderCitations(chatState.citations);
            }
            if (!answer && result && result.answer) {
              answer = result.answer;
              bubble.innerHTML = UI.renderAnswer(answer);
            }
            // 真实字段：decision(作答/拒答)、degraded(向量检索降级)
            const meta = [];
            if (result && result.decision) meta.push(`后端判定：${result.decision}`);
            if (result && result.degraded) meta.push("已降级：向量检索不可用，仅关键词召回");
            if (meta.length) {
              const line = document.createElement("div");
              line.className = "decision-line";
              line.textContent = meta.join("　|　");
              bubble.appendChild(line);
            }
            if (result && result.message_id) {
              attachAssistantFooter(bubble, {
                id: result.message_id,
                citations_count: (result.citations || []).length
              });
            }
          },
          onError(err) {
            bubble.innerHTML = `<span style="color:#dc2626">回答失败：${UI.esc(err.message)}</span>`;
          }
        }
      );
    } catch (err) {
      bubble.innerHTML = `<span style="color:#dc2626">回答失败：${UI.esc(err.message)}</span>`;
    } finally {
      chatState.streaming = false;
      if (btnSend) btnSend.disabled = false;
    }
  }

  /* ==========================================================
     页面二：历史会话
     接口：GET /sessions、POST /sessions、DELETE /sessions/{id}
     ========================================================== */
  async function pageSessions() {
    view.innerHTML = `
      <div class="page"><div class="page-pad">
        <div class="panel-head" style="padding:0 0 14px;border:none">
          <span class="muted">会话由提问自动创建，也可以手动新建并命名</span>
          <div class="spacer"></div>
          <button class="btn btn-primary btn-sm" id="btn-create-session">新建会话</button>
        </div>
        <div class="session-list" id="session-list"><div class="empty">加载中…</div></div>
      </div></div>`;

    document.getElementById("btn-create-session").addEventListener("click", async () => {
      const title = prompt("给会话起个标题（可留空）：", "课堂答疑");
      if (title === null) return;
      try {
        const s = await api("/sessions", { method: "POST", body: { title: title || null } });
        UI.toast("会话已创建", "success");
        location.hash = `#/chat?session=${s.id}`;
      } catch (err) {
        UI.toast(err.message, "error");
      }
    });

    await loadSessions();
  }

  async function loadSessions() {
    const box = document.getElementById("session-list");
    box.innerHTML = `<div class="empty">加载中…</div>`;
    try {
      const list = await api("/sessions");
      if (!list || list.length === 0) {
        box.innerHTML = `<div class="empty">还没有会话，去「智能问答」提一个问题就会自动创建</div>`;
        return;
      }
      box.innerHTML = list
        .map(
          (s) => `
        <div class="session-item" data-id="${s.id}">
          <div class="msg-avatar">🗂</div>
          <div>
            <div class="title">${UI.esc(s.title || "未命名会话")}</div>
            <div class="meta">${s.turn_count || 0} 轮 · 最近活跃 ${UI.time(s.last_active_at)}</div>
          </div>
          <div class="spacer"></div>
          <button class="btn btn-sm" data-open="${s.id}">继续对话</button>
          <button class="link-btn danger" data-del="${s.id}">删除</button>
        </div>`
        )
        .join("");

      box.querySelectorAll("[data-open]").forEach((btn) => {
        btn.addEventListener("click", (e) => {
          e.stopPropagation();
          location.hash = `#/chat?session=${btn.dataset.open}`;
        });
      });
      box.querySelectorAll("[data-del]").forEach((btn) => {
        btn.addEventListener("click", async (e) => {
          e.stopPropagation();
          if (!confirm("删除会话会同时删除其中的消息与引用，确定吗？")) return;
          try {
            await api(`/sessions/${btn.dataset.del}`, { method: "DELETE" });
            UI.toast("会话已删除", "success");
            await loadSessions();
          } catch (err) {
            UI.toast(err.message, "error");
          }
        });
      });
    } catch (err) {
      box.innerHTML = `<div class="empty">加载失败：${UI.esc(err.message)}</div>`;
    }
  }

  /* ==========================================================
     页面三：在线测评
     接口：GET /assessment/questions、POST /assessment/submit
     ========================================================== */
  const quizState = { questions: [], count: 5 };

  async function pageQuiz() {
    view.innerHTML = `
      <div class="page"><div class="page-pad">
        <div class="panel-head" style="padding:0 0 14px;border:none">
          <span class="muted">按知识点抽简答题，薄弱知识点优先；提交后进入「待批改」，教师批完即可在下方看到分数</span>
          <div class="spacer"></div>
          <select class="select" id="quiz-count" style="width:110px">
            <option value="3">抽 3 题</option>
            <option value="5" selected>抽 5 题</option>
            <option value="10">抽 10 题</option>
          </select>
          <button class="btn btn-primary btn-sm" id="btn-draw">开始抽题</button>
        </div>
        <div id="quiz-body"><div class="empty">点右上角「开始抽题」</div></div>

        <div class="card" style="padding:0;overflow:hidden;margin-top:16px">
          <div class="panel-head"><b>我的答卷</b><span class="muted">来自 /assessment/my-answers（刷新不丢）</span>
            <div class="spacer"></div>
            <button class="btn btn-sm" id="btn-my-answers">刷新</button>
          </div>
          <div id="my-answers"><div class="empty">加载中…</div></div>
        </div>
      </div></div>`;

    document.getElementById("btn-draw").addEventListener("click", async () => {
      quizState.count = Number(document.getElementById("quiz-count").value);
      await drawQuestions();
    });
    document.getElementById("btn-my-answers").addEventListener("click", loadMyAnswers);
    await loadMyAnswers();
  }

  /** 我的答卷列表：学生提交记录（含待批改/已批改） */
  async function loadMyAnswers() {
    const box = document.getElementById("my-answers");
    if (!box) return;
    try {
      const data = await api("/assessment/my-answers?page=1&size=10");
      const items = (data && data.items) || [];
      const total = (data && data.meta && data.meta.total) || 0;
      box.innerHTML = items.length
        ? `<table class="data"><thead><tr>
             <th class="num">#</th><th>知识点</th><th>我的答案</th><th>得分</th><th>状态</th><th>批语</th><th>提交时间</th>
           </tr></thead><tbody>` +
          items
            .map(
              (a) => `<tr>
                <td class="num">${a.id}</td>
                <td>${UI.esc(a.unit_name)}</td>
                <td class="muted">${UI.esc((a.answer || "").slice(0, 40)) || "-"}</td>
                <td>${a.score} / ${a.max_score}</td>
                <td>${a.status === "已批改" ? '<span class="tag tag-green">已批改</span>' : '<span class="tag tag-orange">待批改</span>'}</td>
                <td class="muted">${UI.esc(a.comment || "-")}</td>
                <td class="muted">${UI.esc(a.created_at || "-")}</td>
              </tr>`
            )
            .join("") +
          `</tbody></table><div class="muted" style="padding:10px 14px">共 ${total} 条作答记录</div>`
        : `<div class="empty">还没有作答记录，先抽题做一份卷子吧</div>`;
    } catch (err) {
      box.innerHTML = `<div class="empty">加载失败：${UI.esc(err.message)}</div>`;
    }
  }

  async function drawQuestions() {
    const box = document.getElementById("quiz-body");
    box.innerHTML = `<div class="empty">抽题中…</div>`;
    try {
      // 后端规则：没有历史学情时必须指定 unit_ids，所以先取已发布的知识单元
      const units = await api("/knowledge/units?state=%E5%B7%B2%E5%8F%91%E5%B8%83&page=1&size=20");
      const unitIds = ((units && units.items) || []).map((u) => u.id).slice(0, 5);
      if (unitIds.length === 0) {
        box.innerHTML = `<div class="empty">还没有“已发布”的知识单元，请先到「知识单元审核」里发布几条再抽题</div>`;
        return;
      }
      const qs = unitIds.map((id) => `unit_ids=${id}`).join("&");
      const list = await api(`/assessment/questions?count=${quizState.count}&${qs}`);
      quizState.questions = list || [];
      if (quizState.questions.length === 0) {
        box.innerHTML = `<div class="empty">这些知识点暂时抽不出题目</div>`;
        return;
      }
      box.innerHTML =
        `<div class="quiz-list">` +
        quizState.questions
          .map(
            (q, i) => `
        <div class="quiz-card">
          <div class="quiz-head">
            <span class="tag tag-blue">第 ${i + 1} 题</span>
            <span class="muted">${UI.esc(q.question_type)} · ${q.max_score} 分 · 知识点：${UI.esc(q.unit_name)}</span>
          </div>
          <p class="quiz-q">${UI.esc(q.question)}</p>
          <textarea class="textarea" data-answer="${q.question_id}" placeholder="在这里作答…"></textarea>
        </div>`
          )
          .join("") +
        `</div>
        <div class="row" style="justify-content:flex-end;margin-top:14px">
          <button class="btn btn-primary" id="btn-submit-quiz">提交答卷</button>
        </div>
        <div id="quiz-result"></div>`;

      document.getElementById("btn-submit-quiz").addEventListener("click", submitQuiz);
    } catch (err) {
      box.innerHTML = `<div class="empty">抽题失败：${UI.esc(err.message)}</div>`;
    }
  }

  async function submitQuiz() {
    const answers = [];
    document.querySelectorAll("[data-answer]").forEach((el) => {
      const text = el.value.trim();
      if (text) answers.push({ question_id: Number(el.dataset.answer), answer: text });
    });
    if (answers.length === 0) return UI.toast("至少作答一道题", "error");

    try {
      const result = await api("/assessment/submit", { method: "POST", body: { answers } });
      const detailRows = (result.details || [])
        .map(
          (d) => `
        <tr>
          <td>#${d.question_id}</td>
          <td>${d.score} / ${d.max_score}</td>
          <td>${d.correct ? '<span class="tag tag-green">正确</span>' : '<span class="tag tag-red">需订正</span>'}</td>
          <td class="muted">${UI.esc(d.comment || "-")}</td>
        </tr>`
        )
        .join("");
      document.getElementById("quiz-result").innerHTML = `
        <div class="result-box">
          <div class="score">得分 <b>${result.total_score}</b> / ${result.max_score}
            ${result.pending_count ? `<span class="tag tag-orange">${result.pending_count} 题待批改</span>` : ""}</div>
          ${detailRows ? `<table class="data"><thead><tr><th>题目</th><th>得分</th><th>判定</th><th>评语</th></tr></thead><tbody>${detailRows}</tbody></table>` : ""}
        </div>`;
      UI.toast("答卷已提交，等待教师批改", "success");
      // 立刻刷新下方「我的答卷」，让“提交成功但看不到记录”的问题不再出现
      await loadMyAnswers();
    } catch (err) {
      UI.toast(err.message, "error");
    }
  }

  /* ==========================================================
     页面四：学情看板
     接口：GET /assessment/dashboard、/mastery、/wrong
     ========================================================== */
  async function pageDashboard() {
    // 同一套接口，两种视角：教师看课程维度，学生只看自己（后端已按角色分流）
    const weakTitle = isTeacher ? "班级薄弱知识点（课程维度）" : "我的薄弱知识点";
    const weakHint = isTeacher
      ? "教师账号看到的是全班数据；下面的掌握度/错题本属于当前登录账号"
      : "来自 /assessment/dashboard";
    view.innerHTML = `
      <div class="page"><div class="page-pad">
        <div class="card" style="padding:0;overflow:hidden">
          <div class="panel-head"><b>${weakTitle}</b><span class="muted">${weakHint}</span></div>
          <div id="dash-weak"><div class="empty">加载中…</div></div>
        </div>
        <div class="card" style="padding:0;overflow:hidden;margin-top:16px">
          <div class="panel-head"><b>我的掌握度</b><span class="muted">来自 /assessment/mastery</span></div>
          <div id="dash-mastery"><div class="empty">加载中…</div></div>
        </div>
        <div class="card" style="padding:0;overflow:hidden;margin-top:16px">
          <div class="panel-head"><b>错题本</b><span class="muted">来自 /assessment/wrong</span></div>
          <div id="dash-wrong"><div class="empty">加载中…</div></div>
        </div>
      </div></div>`;

    // 薄弱知识点 + 高频未命中问题
    try {
      const dash = await api("/assessment/dashboard");
      const weak = dash.weak_units || [];
      const unanswered = dash.top_unanswered_questions || [];
      document.getElementById("dash-weak").innerHTML =
        (weak.length
          ? `<table class="data"><thead><tr><th>知识点</th><th>掌握度</th><th>作答次数</th><th>正确次数</th></tr></thead><tbody>` +
            weak
              .map(
                (w) => `<tr><td>${UI.esc(w.unit_name)}</td>
                  <td><span class="${w.value < 0.6 ? "tag tag-red" : "tag tag-orange"}">${(w.value * 100).toFixed(0)}%</span></td>
                  <td>${w.attempts}</td><td>${w.correct}</td></tr>`
              )
              .join("") +
            `</tbody></table>`
          : `<div class="empty">还没有答题数据（先去「在线测评」做几题）</div>`) +
        (unanswered.length
          ? `<div class="detail-box" style="margin:14px"><h5>高频未命中问题（检索证据不足）</h5><p>${unanswered.map((q) => "· " + UI.esc(q)).join("<br>")}</p></div>`
          : "");
    } catch (err) {
      document.getElementById("dash-weak").innerHTML = `<div class="empty">加载失败：${UI.esc(err.message)}</div>`;
    }

    // 掌握度
    try {
      const list = await api("/assessment/mastery");
      document.getElementById("dash-mastery").innerHTML = list.length
        ? `<table class="data"><thead><tr><th>知识点</th><th>掌握度</th><th>作答/正确</th></tr></thead><tbody>` +
          list
            .map(
              (m) => `<tr><td>${UI.esc(m.unit_name)}</td>
                <td><div class="bar"><i style="width:${Math.round(m.value * 100)}%"></i></div>${(m.value * 100).toFixed(0)}%</td>
                <td>${m.attempts} / ${m.correct}</td></tr>`
            )
            .join("") +
          `</tbody></table>`
        : `<div class="empty">还没有掌握度数据</div>`;
    } catch (err) {
      document.getElementById("dash-mastery").innerHTML = `<div class="empty">加载失败：${UI.esc(err.message)}</div>`;
    }

    // 错题本
    try {
      const list = await api("/assessment/wrong?limit=20");
      document.getElementById("dash-wrong").innerHTML = list.length
        ? `<table class="data"><thead><tr><th>得分</th><th>满分</th><th>待批改</th></tr></thead><tbody>` +
          list
            .map(
              (w) => `<tr><td>${w.total_score}</td><td>${w.max_score}</td><td>${w.pending_count}</td></tr>`
            )
            .join("") +
          `</tbody></table>`
        : `<div class="empty">还没有错题记录</div>`;
    } catch (err) {
      document.getElementById("dash-wrong").innerHTML = `<div class="empty">加载失败：${UI.esc(err.message)}</div>`;
    }
  }

  /* ==========================================================
     页面四之二：答卷批改（教师 / 助教 / 管理员）
     接口：GET /assessment/pending、POST /assessment/{id}/grade、POST /assessment/auto-grade
     ========================================================== */
  async function pageAnswers() {
    view.innerHTML = `
      <div class="page"><div class="page-pad">
        <div class="panel-head" style="padding:0 0 14px;border:none">
          <span class="muted">学生提交的简答题会先进入这里；可逐条给分，也可一键按关键词覆盖率自动判分</span>
          <div class="spacer"></div>
          <button class="btn btn-sm" id="btn-ans-refresh">刷新</button>
          <button class="btn btn-primary btn-sm" id="btn-ans-auto">一键自动批改</button>
        </div>
        <div id="ans-body"><div class="empty">加载中…</div></div>
      </div></div>`;

    document.getElementById("btn-ans-refresh").addEventListener("click", loadPendingAnswers);
    document.getElementById("btn-ans-auto").addEventListener("click", autoGradeAll);
    await loadPendingAnswers();
  }

  /** 待批改列表 */
  async function loadPendingAnswers() {
    const box = document.getElementById("ans-body");
    if (!box) return;
    try {
      const list = await api("/assessment/pending?limit=50");
      box.innerHTML = list.length
        ? `<table class="data"><thead><tr>
             <th class="num">#</th><th>知识点</th><th>学生答案</th><th>参考题目</th>
             <th style="width:110px">分数</th><th style="width:200px">评语</th><th>操作</th>
           </tr></thead><tbody>` +
          list
            .map(
              (a) => `<tr>
                <td class="num">${a.id}</td>
                <td>${UI.esc(a.unit_name)}<div class="muted">${UI.esc((a.question || "").slice(0, 24))}…</div></td>
                <td class="muted">${UI.esc(a.answer || "（未作答）")}</td>
                <td class="muted">${a.max_score} 分</td>
                <td><input class="input" data-score="${a.id}" type="number" min="0" max="${a.max_score}" step="0.5"
                          value="${a.max_score}" style="width:90px;height:32px" /></td>
                <td><input class="input" data-comment="${a.id}" placeholder="可选" style="width:100%;height:32px" /></td>
                <td><button class="btn btn-primary btn-sm" data-grade="${a.id}">批改</button></td>
              </tr>`
            )
            .join("") +
          `</tbody></table>`
        : `<div class="empty">没有待批改的答卷（学生提交后会出现在这里）</div>`;

      box.querySelectorAll("[data-grade]").forEach((btn) => {
        btn.addEventListener("click", () => gradeOne(Number(btn.dataset.grade)));
      });
    } catch (err) {
      box.innerHTML = `<div class="empty">加载失败：${UI.esc(err.message)}</div>`;
    }
  }

  /** 单条批改：读本行分数与评语后提交 */
  async function gradeOne(id) {
    const scoreInput = document.querySelector(`[data-score="${id}"]`);
    const commentInput = document.querySelector(`[data-comment="${id}"]`);
    const score = Number(scoreInput ? scoreInput.value : 0);
    if (Number.isNaN(score)) return UI.toast("请填写有效分数", "error");
    try {
      await api(`/assessment/${id}/grade`, {
        method: "POST",
        body: { score, comment: (commentInput && commentInput.value.trim()) || "" }
      });
      UI.toast(`第 ${id} 条已批改（${score} 分）`, "success");
      await loadPendingAnswers();
    } catch (err) {
      UI.toast(err.message, "error");
    }
  }

  /** 一键自动批改整批队列 */
  async function autoGradeAll() {
    try {
      UI.toast("正在自动批改…");
      const r = await api("/assessment/auto-grade?limit=100", { method: "POST" });
      UI.toast(`自动批改完成：成功 ${r.graded} 条，失败 ${r.failed} 条`, "success");
      await loadPendingAnswers();
    } catch (err) {
      UI.toast(err.message, "error");
    }
  }

  /* ==========================================================
     页面五：课件资料（三种角色都能看原文；上传与维护只给教师）
     接口：GET/POST /documents、GET /documents/{id}/file、
           PATCH/DELETE /documents/{id}、/{id}/task、POST /{id}/reindex
     ========================================================== */
  async function pageDocuments() {
    view.innerHTML = `
      <div class="page"><div class="page-pad">
        <div class="panel-head" style="padding:0 0 14px;border:none">
          <span class="muted">${isTeacher
            ? "上传 PDF 会同步解析：切片 → 生成候选知识单元 → 建向量索引"
            : "点「查看原文」可直接在浏览器里读 PDF；上传与维护由教师完成"}</span>
          <div class="spacer"></div>
          ${isTeacher
            ? `<input class="input" id="doc-file" type="file" accept="application/pdf"
                     style="width:220px;height:34px;padding:5px 8px" />
               <button class="btn btn-primary btn-sm" id="btn-upload">上传并解析</button>`
            : ""}
        </div>
        <div class="table-wrap">
          <table class="data">
            <thead><tr>
              <th class="num">#</th><th>文档标题</th><th>文件名</th><th>类型</th><th>页数</th>
              <th>切片</th><th>状态</th><th>上传时间</th><th>操作</th>
            </tr></thead>
            <tbody id="doc-body"><tr><td colspan="9" class="empty">加载中…</td></tr></tbody>
          </table>
        </div>
      </div></div>`;

    await reloadDocuments();

    // 上传区只对教师渲染，学生页面里没有这个按钮，绑定前必须判空
    const uploadBtn = document.getElementById("btn-upload");
    if (uploadBtn) uploadBtn.addEventListener("click", async () => {
      const fileInput = document.getElementById("doc-file");
      if (!fileInput.files || !fileInput.files[0]) return UI.toast("请先选择一个 PDF 文件", "error");
      const fd = new FormData();
      fd.append("file", fileInput.files[0]);
      fd.append("doc_type", "课件");
      try {
        UI.toast("上传中，正在解析…");
        await api("/documents", { method: "POST", body: fd });
        UI.toast("上传并解析完成", "success");
        fileInput.value = "";
        await reloadDocuments();
      } catch (err) {
        UI.toast(err.message, "error");
      }
    });
  }

  async function reloadDocuments() {
    const body = document.getElementById("doc-body");
    if (!body) return;
    try {
      const page = await api("/documents?page=1&size=50");
      const items = (page && page.items) || [];
      if (items.length === 0) {
        body.innerHTML = `<tr><td colspan="9" class="empty">${isTeacher
          ? "还没有文档，点右上角上传一份课件 PDF"
          : "教师还没有上传课件"}</td></tr>`;
        return;
      }
      body.innerHTML = items
        .map(
          (d, i) => `
        <tr>
          <td class="num">${i + 1}</td>
          <td>${UI.esc(d.title)}</td>
          <td class="muted">${UI.esc(d.filename)}</td>
          <td>${UI.esc(d.doc_type)}</td>
          <td>${d.page_count || 0}</td>
          <td>${d.chunk_count || 0}</td>
          <td>${d.status === "已解析" ? '<span class="tag tag-green">已解析</span>' : `<span class="tag tag-gray">${UI.esc(d.status)}</span>`}</td>
          <td class="muted">${UI.time(d.created_at)}</td>
          <td>
            <button class="link-btn" data-open="${d.id}">查看原文</button>
            <button class="link-btn" data-dl="${d.id}">下载</button>
            <button class="link-btn" data-detail="${d.id}">详情</button>
            ${isTeacher
              ? `<button class="link-btn" data-task="${d.id}">解析进度</button>
                 <button class="link-btn" data-edit="${d.id}">改信息</button>
                 <button class="link-btn" data-reindex="${d.id}">重建索引</button>
                 <button class="link-btn danger" data-del="${d.id}">删除</button>`
              : ""}
          </td>
        </tr>`
        )
        .join("");

      body.querySelectorAll("[data-open]").forEach((btn) => {
        btn.addEventListener("click", () => openOriginal(btn.dataset.open));
      });
      body.querySelectorAll("[data-dl]").forEach((btn) => {
        btn.addEventListener("click", () => openOriginal(btn.dataset.dl, 0, true));
      });
      body.querySelectorAll("[data-detail]").forEach((btn) => {
        btn.addEventListener("click", () => showDocDetail(btn.dataset.detail));
      });
      body.querySelectorAll("[data-task]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          try {
            const t = await api(`/documents/${btn.dataset.task}/task`);
            openModal(
              "解析进度",
              `<div class="kv">
                <div><b>阶段</b><span>${UI.esc(t.stage || "-")}</span></div>
                <div><b>进度</b><span>${t.progress}%</span></div>
                <div><b>错误</b><span>${UI.esc(t.error_msg || "无")}</span></div>
              </div>`,
              `<button class="btn" data-close>关闭</button>`
            ).querySelector("[data-close]").addEventListener("click", (e) => e.target.closest(".modal-mask").remove());
          } catch (err) {
            UI.toast(err.message, "error");
          }
        });
      });
      body.querySelectorAll("[data-edit]").forEach((btn) => {
        const doc = items.find((x) => String(x.id) === btn.dataset.edit);
        btn.addEventListener("click", () => openDocEdit(doc));
      });
      body.querySelectorAll("[data-reindex]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          try {
            UI.toast("正在重建索引…");
            await api(`/documents/${btn.dataset.reindex}/reindex`, { method: "POST" });
            UI.toast("索引重建完成", "success");
            await reloadDocuments();
          } catch (err) {
            UI.toast(err.message, "error");
          }
        });
      });
      body.querySelectorAll("[data-del]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          if (!confirm("删除文档会同时清掉切片、知识单元、引用与向量，确定吗？")) return;
          try {
            await api(`/documents/${btn.dataset.del}`, { method: "DELETE" });
            UI.toast("已删除", "success");
            await reloadDocuments();
          } catch (err) {
            UI.toast(err.message, "error");
          }
        });
      });
    } catch (err) {
      body.innerHTML = `<tr><td colspan="9" class="empty">加载失败：${UI.esc(err.message)}</td></tr>`;
    }
  }

  async function showDocDetail(id) {
    try {
      const d = await api(`/documents/${id}`);
      openModal(
        "文档详情",
        `<div class="kv">
          <div><b>标题</b><span>${UI.esc(d.title)}</span></div>
          <div><b>文件名</b><span>${UI.esc(d.filename)}</span></div>
          <div><b>课程</b><span>${UI.esc(d.course_id || "-")}</span></div>
          <div><b>类型</b><span>${UI.esc(d.doc_type)}</span></div>
          <div><b>页数 / 切片</b><span>${d.page_count} / ${d.chunk_count}</span></div>
          <div><b>状态</b><span>${UI.esc(d.status)}</span></div>
          <div><b>错误信息</b><span>${UI.esc(d.error_msg || "无")}</span></div>
          <div><b>上传时间</b><span>${UI.time(d.created_at)}</span></div>
        </div>`,
        `<button class="btn" data-close>关闭</button>`
      ).querySelector("[data-close]").addEventListener("click", (e) => e.target.closest(".modal-mask").remove());
    } catch (err) {
      UI.toast(err.message, "error");
    }
  }

  function openDocEdit(doc) {
    const mask = openModal(
      "修改文档信息",
      `<div class="field"><label>标题</label><input class="input" id="d-title" value="${UI.esc(doc.title)}" /></div>
       <div class="field"><label>课程编号</label><input class="input" id="d-course" value="${UI.esc(doc.course_id || "")}" placeholder="留空表示不限" /></div>
       <div class="field"><label>文档类型</label>
         <select class="select" id="d-type">
           ${["课件", "教材", "习题", "大纲"].map((t) => `<option ${doc.doc_type === t ? "selected" : ""}>${t}</option>`).join("")}
         </select>
       </div>`,
      `<button class="btn" data-close>取消</button><button class="btn btn-primary" id="d-ok">保存</button>`
    );
    mask.querySelector("[data-close]").addEventListener("click", () => mask.remove());
    mask.querySelector("#d-ok").addEventListener("click", async () => {
      try {
        await api(`/documents/${doc.id}`, {
          method: "PATCH",
          body: {
            title: mask.querySelector("#d-title").value.trim() || null,
            course_id: mask.querySelector("#d-course").value.trim() || null,
            doc_type: mask.querySelector("#d-type").value
          }
        });
        UI.toast("已保存", "success");
        mask.remove();
        await reloadDocuments();
      } catch (err) {
        UI.toast(err.message, "error");
      }
    });
  }

  /* ==========================================================
     页面六：知识单元审核
     接口：GET /knowledge/units、PATCH /units/{id}、
           POST /units/review、/units/state、/units/publish、/units/submit、/units/rollback
     ========================================================== */
  const reviewState = { state: "待审核", items: [], selectedId: null };

  async function pageReview() {
    view.innerHTML = `
      <div class="page">
        <div class="panel-head">
          <div class="tabs" id="review-tabs">
            <button class="tab active" data-state="待审核">待审核</button>
            <button class="tab" data-state="候选">候选</button>
            <button class="tab" data-state="已发布">已发布</button>
            <button class="tab" data-state="已失效">已失效</button>
            <button class="tab" data-state="归档">归档</button>
          </div>
          <div class="spacer"></div>
          <button class="btn btn-sm" id="btn-submit-batch">整篇提交审核</button>
          <button class="btn btn-sm" id="btn-publish">发布并切索引</button>
          <button class="btn btn-sm" id="btn-rollback">版本回滚</button>
        </div>

        <div class="page-pad" style="padding-bottom:0">
          <div class="table-wrap">
            <table class="data">
              <thead><tr>
                <th class="num">#</th><th>知识标题</th><th>章节</th><th>页码</th>
                <th>锚点</th><th>状态</th><th>要素分</th><th>操作</th>
              </tr></thead>
              <tbody id="review-body"><tr><td colspan="8" class="empty">加载中…</td></tr></tbody>
            </table>
          </div>
        </div>

        <div class="review-detail">
          <div class="detail-box">
            <h5>知识内容（可人工修正标题 / 摘要）</h5>
            <p id="review-content">请在上方列表点击一行查看内容</p>
            <div class="row" style="justify-content:flex-start;margin-top:10px">
              <button class="btn btn-sm" id="btn-fix" disabled>修正标题/摘要</button>
            </div>
          </div>
          <div>
            <div class="detail-box" style="max-height:150px">
              <h5>驳回 / 失效理由（退回与状态迁移必须填写）</h5>
              <textarea class="textarea" id="review-reason" placeholder="例如：摘要与课件原文不一致，请重新抽取"></textarea>
            </div>
            <div class="row" style="justify-content:flex-end;margin-top:12px">
              <button class="btn" id="btn-reject">驳回</button>
              <button class="btn btn-primary" id="btn-approve">通过并发布</button>
            </div>
          </div>
        </div>
      </div>`;

    document.getElementById("review-tabs").addEventListener("click", (e) => {
      const tab = e.target.closest(".tab");
      if (!tab) return;
      document.querySelectorAll("#review-tabs .tab").forEach((t) => t.classList.remove("active"));
      tab.classList.add("active");
      reviewState.state = tab.dataset.state;
      reviewState.selectedId = null;
      resetDetail();
      loadReviewUnits();
    });

    document.getElementById("btn-approve").addEventListener("click", () => doReview(true));
    document.getElementById("btn-reject").addEventListener("click", () => doReview(false));
    document.getElementById("btn-submit-batch").addEventListener("click", submitBatch);
    document.getElementById("btn-publish").addEventListener("click", publishSelected);
    document.getElementById("btn-rollback").addEventListener("click", rollbackVersion);
    document.getElementById("btn-fix").addEventListener("click", fixSelected);

    await loadReviewUnits();
  }

  function resetDetail() {
    const c = document.getElementById("review-content");
    if (c) c.textContent = "请在上方列表点击一行查看内容";
    const r = document.getElementById("review-reason");
    if (r) r.value = "";
    const f = document.getElementById("btn-fix");
    if (f) f.disabled = true;
  }

  async function loadReviewUnits() {
    const body = document.getElementById("review-body");
    body.innerHTML = `<tr><td colspan="8" class="empty">加载中…</td></tr>`;
    try {
      const page = await api(`/knowledge/units?state=${encodeURIComponent(reviewState.state)}&page=1&size=50`);
      reviewState.items = (page && page.items) || [];
      if (reviewState.items.length === 0) {
        body.innerHTML = `<tr><td colspan="8" class="empty">该状态下暂无知识单元</td></tr>`;
        return;
      }
      body.innerHTML = reviewState.items
        .map(
          (u, i) => `
        <tr data-id="${u.id}">
          <td class="num">${i + 1}</td>
          <td>${UI.esc(u.name)}</td>
          <td class="muted">${UI.esc(u.chapter || "-")}${u.section ? " / " + UI.esc(u.section) : ""}</td>
          <td>${u.page_no || 0}</td>
          <td class="muted">${UI.esc(u.anchor || "-")}</td>
          <td>${STATE_TAG[u.state] || UI.esc(u.state)}</td>
          <td>${(u.element_score || 0).toFixed(2)}</td>
          <td>
            <button class="link-btn" data-view="${u.id}">查看</button>
            ${u.state === "已发布" ? `<button class="link-btn danger" data-expire="${u.id}">置为失效</button>` : ""}
            ${u.state === "已失效" ? `<button class="link-btn" data-archive="${u.id}">归档</button>` : ""}
            ${u.state === "候选" ? `<button class="link-btn" data-submit="${u.id}">提交审核</button>` : ""}
          </td>
        </tr>`
        )
        .join("");

      // 点行选中，右侧显示详情
      body.querySelectorAll("tr[data-id]").forEach((tr) => {
        tr.addEventListener("click", (e) => {
          if (e.target.closest("button")) return;
          selectUnit(Number(tr.dataset.id));
        });
      });
      // 行内快捷操作：状态迁移（走 /units/state）
      body.querySelectorAll("[data-expire]").forEach((btn) => {
        btn.addEventListener("click", () => changeState(Number(btn.dataset.expire), "已失效"));
      });
      body.querySelectorAll("[data-archive]").forEach((btn) => {
        btn.addEventListener("click", () => changeState(Number(btn.dataset.archive), "归档"));
      });
      // 候选单元：按所属文档整批提交审核
      body.querySelectorAll("[data-submit]").forEach((btn) => {
        btn.addEventListener("click", () => submitByUnit(Number(btn.dataset.submit)));
      });
    } catch (err) {
      body.innerHTML = `<tr><td colspan="8" class="empty">加载失败：${UI.esc(err.message)}</td></tr>`;
    }
  }

  function selectUnit(id) {
    reviewState.selectedId = id;
    const unit = reviewState.items.find((u) => u.id === id);
    document.querySelectorAll("#review-body tr").forEach((tr) => {
      tr.classList.toggle("selected", Number(tr.dataset.id) === id);
    });
    document.getElementById("review-content").textContent = unit
      ? `${unit.name}\n\n${unit.summary || "（该单元没有摘要）"}\n\n章节：${unit.chapter || "-"}${unit.section ? " / " + unit.section : ""}\n锚点：${unit.anchor || "-"}　页码：${unit.page_no || 0}`
      : "";
    document.getElementById("btn-fix").disabled = !unit;
  }

  /** 通过 / 驳回（POST /knowledge/units/review） */
  async function doReview(approve) {
    if (!reviewState.selectedId) return UI.toast("请先在列表中选择一个知识单元", "error");
    const reason = document.getElementById("review-reason").value.trim();
    if (!approve && !reason) return UI.toast("退回必须填写理由", "error");
    try {
      const r = await api("/knowledge/units/review", {
        method: "POST",
        body: { unit_ids: [reviewState.selectedId], approve, reason: approve ? null : reason }
      });
      UI.toast(`操作成功：${r.count} 条 → ${r.target_state}`, "success");
      reviewState.selectedId = null;
      resetDetail();
      await loadReviewUnits();
    } catch (err) {
      UI.toast(err.message, "error");
    }
  }

  /** 置为失效 / 归档（POST /knowledge/units/state，已发布时后端要求理由） */
  async function changeState(unitId, target) {
    const reason = prompt(`把该知识单元置为「${target}」的原因（可留空，已发布转失效建议填写）：`, "");
    if (reason === null) return;
    try {
      await api("/knowledge/units/state", {
        method: "POST",
        body: { unit_ids: [unitId], target_state: target, reason: reason || null }
      });
      UI.toast(`已变更为 ${target}`, "success");
      reviewState.selectedId = null;
      resetDetail();
      await loadReviewUnits();
    } catch (err) {
      UI.toast(err.message, "error");
    }
  }

  /** 候选单元按文档整批提交审核（POST /knowledge/units/submit?document_id=） */
  async function submitByUnit(unitId) {
    const unit = reviewState.items.find((u) => u.id === unitId);
    if (!unit) return;
    try {
      const r = await api(`/knowledge/units/submit?document_id=${unit.document_id}`, { method: "POST" });
      UI.toast(`已提交审核：${r.count} 条`, "success");
      await loadReviewUnits();
    } catch (err) {
      UI.toast(err.message, "error");
    }
  }

  /** 整篇提交：问一下文档 id */
  async function submitBatch() {
    const docId = prompt("要提交的文档 ID（可在「我的文档」列表查看）：", "");
    if (!docId) return;
    try {
      const r = await api(`/knowledge/units/submit?document_id=${Number(docId)}`, { method: "POST" });
      UI.toast(`已提交审核：${r.count} 条`, "success");
      await loadReviewUnits();
    } catch (err) {
      UI.toast(err.message, "error");
    }
  }

  /** 发布（POST /knowledge/units/publish：发布 + 向量索引版本切换） */
  async function publishSelected() {
    if (!reviewState.selectedId) return UI.toast("请先选中一个知识单元（发布以单个为粒度演示）", "error");
    const note = prompt("版本说明（可留空）：", "课堂演示发布");
    if (note === null) return;
    try {
      const r = await api("/knowledge/units/publish", {
        method: "POST",
        body: { unit_ids: [reviewState.selectedId], version_note: note || null }
      });
      UI.toast(`已发布 ${r.published_count} 条，索引版本 ${r.version}，切换${r.switched ? "成功" : "失败"}`, "success");
      await loadReviewUnits();
    } catch (err) {
      UI.toast(err.message, "error");
    }
  }

  /** 回滚（POST /knowledge/units/rollback?version=） */
  async function rollbackVersion() {
    const version = prompt("要回滚到的索引版本号，例如 ku_v20261228：", "");
    if (!version) return;
    try {
      const r = await api(`/knowledge/units/rollback?version=${encodeURIComponent(version)}`, { method: "POST" });
      UI.toast(`已回滚：版本 ${r.version}，切换${r.switched ? "成功" : "失败"}`, "success");
      await loadReviewUnits();
    } catch (err) {
      UI.toast(err.message, "error");
    }
  }

  /** 人工修正标题 / 摘要（PATCH /knowledge/units/{id}） */
  function fixSelected() {
    const unit = reviewState.items.find((u) => u.id === reviewState.selectedId);
    if (!unit) return;
    const mask = openModal(
      "人工修正知识单元",
      `<div class="field"><label>标题</label><input class="input" id="u-name" value="${UI.esc(unit.name)}" /></div>
       <div class="field"><label>摘要</label><textarea class="textarea" id="u-summary">${UI.esc(unit.summary || "")}</textarea></div>`,
      `<button class="btn" data-close>取消</button><button class="btn btn-primary" id="u-ok">保存</button>`
    );
    mask.querySelector("[data-close]").addEventListener("click", () => mask.remove());
    mask.querySelector("#u-ok").addEventListener("click", async () => {
      try {
        await api(`/knowledge/units/${unit.id}`, {
          method: "PATCH",
          body: {
            name: mask.querySelector("#u-name").value.trim() || null,
            summary: mask.querySelector("#u-summary").value.trim() || null
          }
        });
        UI.toast("已修正", "success");
        mask.remove();
        await loadReviewUnits();
      } catch (err) {
        UI.toast(err.message, "error");
      }
    });
  }

  /* ==========================================================
     页面七：知识图谱（MySQL 两表模拟）
     接口：GET /kg/subgraph、/kg/nodes/{id}、/kg/neighbors、POST /kg/build
     ========================================================== */
  async function pageKg() {
    view.innerHTML = `
      <div class="page"><div class="page-pad">
        <div class="card" style="padding:18px">
          <b>按文档查子图</b>
          <div class="row" style="margin-top:12px">
            <input class="input" id="kg-doc" placeholder="文档 ID" style="width:140px" />
            <button class="btn btn-primary btn-sm" id="btn-kg-graph">查子图</button>
            <button class="btn btn-sm" id="btn-kg-build">重建该文档图谱</button>
            <span class="muted">图谱节点 / 关系存在 MySQL 的 kg_nodes、kg_edges 两张表</span>
          </div>
        </div>

        <div class="card" style="padding:18px;margin-top:16px">
          <b>按节点查邻域</b>
          <div class="row" style="margin-top:12px">
            <input class="input" id="kg-node" placeholder="节点 ID" style="width:140px" />
            <select class="select" id="kg-hops" style="width:110px">
              <option value="1">1 跳</option><option value="2">2 跳</option><option value="3">3 跳</option>
            </select>
            <button class="btn btn-primary btn-sm" id="btn-kg-neighbors">查邻域</button>
          </div>
          <div id="kg-result" style="margin-top:16px"><div class="empty">先输入节点或文档 ID 查询</div></div>
        </div>
      </div></div>`;

    document.getElementById("btn-kg-graph").addEventListener("click", async () => {
      const docId = document.getElementById("kg-doc").value.trim();
      if (!docId) return UI.toast("请输入文档 ID", "error");
      const box = document.getElementById("kg-result");
      box.innerHTML = `<div class="empty">查询中…</div>`;
      try {
        const g = await api(`/kg/subgraph?document_id=${Number(docId)}`);
        const rows = (g.nodes || [])
          .map(
            (n) => `<tr><td>${n.id}</td><td>${UI.esc(n.name)}</td><td>${UI.esc(n.node_type)}</td>
              <td>${n.degree}</td><td>${n.mastery == null ? "-" : (n.mastery * 100).toFixed(0) + "%"}</td></tr>`
          )
          .join("");
        box.innerHTML = `
          <div class="muted" style="margin-bottom:8px">节点 ${(g.nodes || []).length} 个 · 关系 ${(g.edges || []).length} 条</div>
          ${rows
            ? `<table class="data"><thead><tr><th>ID</th><th>名称</th><th>类型</th><th>度数</th><th>掌握度</th></tr></thead><tbody>${rows}</tbody></table>`
            : `<div class="empty">该文档还没有图谱节点，可点「重建该文档图谱」</div>`}`;
      } catch (err) {
        box.innerHTML = `<div class="empty">查询失败：${UI.esc(err.message)}</div>`;
      }
    });

    document.getElementById("btn-kg-build").addEventListener("click", async () => {
      const docId = document.getElementById("kg-doc").value.trim();
      if (!docId) return UI.toast("请输入文档 ID", "error");
      try {
        UI.toast("正在重建图谱…");
        const r = await api(`/kg/build?document_id=${Number(docId)}`, { method: "POST" });
        UI.toast(`重建完成：节点 ${r.nodes || 0} / 关系 ${r.edges || 0}`, "success");
      } catch (err) {
        UI.toast(err.message, "error");
      }
    });

    document.getElementById("btn-kg-neighbors").addEventListener("click", async () => {
      const nodeId = document.getElementById("kg-node").value.trim();
      if (!nodeId) return UI.toast("请输入节点 ID", "error");
      const hops = document.getElementById("kg-hops").value;
      const box = document.getElementById("kg-result");
      box.innerHTML = `<div class="empty">查询中…</div>`;
      try {
        const [node, nodes] = await Promise.all([
          api(`/kg/nodes/${Number(nodeId)}`),
          api(`/kg/neighbors?node_id=${Number(nodeId)}&hops=${hops}`)
        ]);
        const rows = (nodes || [])
          .map(
            (n) => `<tr><td>${n.id}</td><td>${UI.esc(n.name)}</td><td>${UI.esc(n.node_type)}</td><td>${n.degree}</td></tr>`
          )
          .join("");
        box.innerHTML = `
          <div class="kv" style="margin-bottom:10px">
            <div><b>中心节点</b><span>#${node.id} ${UI.esc(node.name)}（${UI.esc(node.node_type)}，度数 ${node.degree}）</span></div>
          </div>
          ${rows
            ? `<table class="data"><thead><tr><th>ID</th><th>名称</th><th>类型</th><th>度数</th></tr></thead><tbody>${rows}</tbody></table>`
            : `<div class="empty">该节点暂无邻居</div>`}`;
      } catch (err) {
        box.innerHTML = `<div class="empty">查询失败：${UI.esc(err.message)}</div>`;
      }
    });
  }

  /* ==========================================================
     页面八：用户与角色管理（仅管理员）
     接口：GET /users、/users/stats、POST /users、PATCH /users/{id}、/{id}/reset-password
     ========================================================== */
  const userState = { page: 1, size: 10, keyword: "", role: "" };

  async function pageUsers() {
    view.innerHTML = `
      <div class="page"><div class="page-pad">
        <div class="stat-grid" id="user-stats"></div>

        <div class="panel-head" style="padding:0 0 14px;border:none">
          <input class="input" id="user-keyword" placeholder="搜索用户名 / 姓名，回车确认" style="width:220px" />
          <select class="select" id="user-role-filter" style="width:140px">
            <option value="">全部角色</option>
            <option>学生</option><option>教师</option><option>助教</option><option>管理员</option>
          </select>
          <div class="spacer"></div>
          <button class="btn btn-primary" id="btn-new-user">新增用户</button>
        </div>

        <div class="table-wrap">
          <table class="data">
            <thead><tr>
              <th class="num">#</th><th>用户名</th><th>姓名</th><th>角色</th>
              <th>所属院系</th><th>状态</th><th>创建时间</th><th>操作</th>
            </tr></thead>
            <tbody id="user-body"><tr><td colspan="8" class="empty">加载中…</td></tr></tbody>
          </table>
          <div id="user-pager"></div>
        </div>
      </div></div>`;

    await loadUserStats();
    await loadUsers();

    document.getElementById("btn-new-user").addEventListener("click", () => openUserModal(null));
    document.getElementById("user-role-filter").addEventListener("change", (e) => {
      userState.role = e.target.value;
      userState.page = 1;
      loadUsers();
    });
    document.getElementById("user-keyword").addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        userState.keyword = e.target.value.trim();
        userState.page = 1;
        loadUsers();
      }
    });
  }

  /** 4 张统计卡（全部来自 /users/stats 的真实字段） */
  async function loadUserStats() {
    const box = document.getElementById("user-stats");
    try {
      const s = await api("/users/stats");
      box.innerHTML = `
        <div class="stat-card"><div class="ico">👥</div>
          <div><div class="label">用户总数</div><div class="value">${s.total}</div></div></div>
        <div class="stat-card"><div class="ico">🧑‍🏫</div>
          <div><div class="label">教师人数</div><div class="value">${s.teachers}</div></div></div>
        <div class="stat-card"><div class="ico">📝</div>
          <div><div class="label">待审核单元</div><div class="value">${s.pending_units}</div></div></div>
        <div class="stat-card"><div class="ico">📚</div>
          <div><div class="label">已发布单元</div><div class="value">${s.published_units}</div></div></div>`;
    } catch (err) {
      box.innerHTML = `<div class="empty">统计加载失败：${UI.esc(err.message)}</div>`;
    }
  }

  async function loadUsers() {
    const body = document.getElementById("user-body");
    body.innerHTML = `<tr><td colspan="8" class="empty">加载中…</td></tr>`;
    const qs = new URLSearchParams({ page: userState.page, size: userState.size });
    if (userState.keyword) qs.set("keyword", userState.keyword);
    if (userState.role) qs.set("role", userState.role);

    try {
      const page = await api(`/users?${qs.toString()}`);
      const items = (page && page.items) || [];
      if (items.length === 0) {
        body.innerHTML = `<tr><td colspan="8" class="empty">没有符合条件的用户</td></tr>`;
      } else {
        body.innerHTML = items
          .map(
            (u, i) => `
          <tr>
            <td class="num">${(userState.page - 1) * userState.size + i + 1}</td>
            <td>${UI.esc(u.username)}</td>
            <td>${UI.esc(u.display_name || "-")}</td>
            <td>${ROLE_TAG[u.role] || UI.esc(u.role)}</td>
            <td class="muted">${UI.esc(u.dept || "-")}</td>
            <td>${u.is_active ? '<span class="tag tag-green">正常</span>' : '<span class="tag tag-gray">已停用</span>'}</td>
            <td class="muted">${UI.time(u.created_at)}</td>
            <td>
              <button class="link-btn" data-edit="${u.id}">编辑</button>
              <button class="link-btn" data-pwd="${u.id}">重置密码</button>
              ${u.username === me.username ? '<span class="muted">当前账号</span>' : `<button class="link-btn danger" data-toggle="${u.id}" data-active="${u.is_active}">${u.is_active ? "停用" : "启用"}</button>`}
            </td>
          </tr>`
          )
          .join("");
      }

      const pager = document.getElementById("user-pager");
      pager.innerHTML = pagerHtml((page && page.meta) || {});
      pager.querySelectorAll("button[data-page]").forEach((btn) => {
        btn.addEventListener("click", () => {
          userState.page = Number(btn.dataset.page);
          loadUsers();
        });
      });

      body.querySelectorAll("[data-edit]").forEach((btn) => {
        const user = items.find((u) => String(u.id) === btn.dataset.edit);
        btn.addEventListener("click", () => openUserModal(user));
      });
      body.querySelectorAll("[data-pwd]").forEach((btn) => {
        btn.addEventListener("click", () => resetPassword(Number(btn.dataset.pwd)));
      });
      body.querySelectorAll("[data-toggle]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          const active = btn.dataset.active === "true";
          try {
            await api(`/users/${btn.dataset.toggle}`, { method: "PATCH", body: { is_active: !active } });
            UI.toast(active ? "已停用该账号" : "已启用该账号", "success");
            await loadUsers();
            await loadUserStats();
          } catch (err) {
            UI.toast(err.message, "error");
          }
        });
      });
    } catch (err) {
      body.innerHTML = `<tr><td colspan="8" class="empty">加载失败：${UI.esc(err.message)}</td></tr>`;
    }
  }

  /** 新增 / 编辑用户弹窗（user 为 null 表示新增） */
  function openUserModal(user) {
    const isEdit = !!user;
    const mask = document.createElement("div");
    mask.className = "modal-mask";
    mask.innerHTML = `
      <div class="modal">
        <h3>${isEdit ? "编辑用户" : "新增用户"}</h3>
        ${
          isEdit
            ? ""
            : `<div class="field"><label>用户名 / 学号</label><input class="input" id="m-username" /></div>
               <div class="field"><label>初始密码（至少 6 位）</label><input class="input" id="m-password" type="password" /></div>`
        }
        <div class="field"><label>姓名</label><input class="input" id="m-name" value="${isEdit ? UI.esc(user.display_name || "") : ""}" /></div>
        <div class="field"><label>角色</label>
          <select class="select" id="m-role">
            ${["学生", "教师", "助教", "管理员"].map((r) => `<option ${isEdit && user.role === r ? "selected" : ""}>${r}</option>`).join("")}
          </select>
        </div>
        <div class="field"><label>所属院系</label><input class="input" id="m-dept" value="${isEdit ? UI.esc(user.dept || "") : "软件工程"}" /></div>
        <div class="modal-foot">
          <button class="btn" id="m-cancel">取消</button>
          <button class="btn btn-primary" id="m-ok">${isEdit ? "保存" : "创建"}</button>
        </div>
      </div>`;
    document.body.appendChild(mask);

    const close = () => mask.remove();
    mask.addEventListener("click", (e) => {
      if (e.target === mask) close();
    });
    mask.querySelector("#m-cancel").addEventListener("click", close);

    mask.querySelector("#m-ok").addEventListener("click", async () => {
      const roleValue = mask.querySelector("#m-role").value;
      const name = mask.querySelector("#m-name").value.trim();
      const dept = mask.querySelector("#m-dept").value.trim();
      try {
        if (isEdit) {
          await api(`/users/${user.id}`, {
            method: "PATCH",
            body: { role: roleValue, display_name: name || null, dept: dept || null }
          });
          UI.toast("已保存", "success");
        } else {
          const username = mask.querySelector("#m-username").value.trim();
          const password = mask.querySelector("#m-password").value;
          if (!username || !password) return UI.toast("用户名与密码必填", "error");
          await api("/users", {
            method: "POST",
            body: { username, password, display_name: name || username, role: roleValue, dept }
          });
          UI.toast("用户已创建", "success");
        }
        close();
        await loadUsers();
        await loadUserStats();
      } catch (err) {
        UI.toast(err.message, "error");
      }
    });
  }

  /** 重置密码（POST /users/{id}/reset-password） */
  function resetPassword(userId) {
    const pwd = prompt("请输入新密码（至少 6 位）：");
    if (!pwd) return;
    api(`/users/${userId}/reset-password`, { method: "POST", body: { new_password: pwd } })
      .then(() => UI.toast("密码已重置", "success"))
      .catch((err) => UI.toast(err.message, "error"));
  }

  /* ==========================================================
     路由
     ========================================================== */
  function parseHash() {
    const raw = (location.hash || "#/chat").replace(/^#\/?/, "");
    const [pathPart, queryPart] = raw.split("?");
    return { key: pathPart || "chat", params: new URLSearchParams(queryPart || "") };
  }

  function route() {
    const { key, params } = parseHash();
    const allowed = visibleMenus().map((m) => m.key);
    const page = allowed.includes(key) ? key : allowed[0] || "chat";

    document.getElementById("page-title").textContent = TITLES[page] || "工作台";
    paintNav(page);

    if (page === "chat") pageChat(params.get("session") ? Number(params.get("session")) : null);
    else if (page === "sessions") pageSessions();
    else if (page === "quiz") pageQuiz();
    else if (page === "dashboard") pageDashboard();
    else if (page === "documents") pageDocuments();
    else if (page === "review") pageReview();
    else if (page === "answers") pageAnswers();
    else if (page === "kg") pageKg();
    else if (page === "users") pageUsers();
  }

  /* ---------------- 顶栏按钮 ---------------- */
  document.getElementById("logout").addEventListener("click", () => {
    Auth.clear();
    location.replace("index.html");
  });
  document.getElementById("btn-docs").addEventListener("click", () => window.open("/docs", "_blank"));
  document.getElementById("btn-refresh").addEventListener("click", route);
  document.getElementById("top-search").addEventListener("keydown", (e) => {
    if (e.key !== "Enter") return;
    const q = e.target.value.trim();
    if (!q) return;
    location.hash = "#/chat";
    setTimeout(() => {
      const input = document.getElementById("chat-input");
      if (input) {
        input.value = q;
        input.focus();
      }
    }, 120);
  });

  /* ---------------- 启动 ---------------- */
  paintUser();
  window.addEventListener("hashchange", route);
  route();
})();
