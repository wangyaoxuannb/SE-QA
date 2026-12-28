/* ============================================================
   SE-QA 主控制台逻辑（console.js）
   结构：登录守卫 → 生成左侧导航 → 按 hash 路由渲染页面
   页面：#/chat 智能问答 · #/sessions 历史会话 · #/documents 我的文档
         #/review 知识单元审核 · #/users 用户与角色管理
   说明：所有数据都来自 /api/v1 的现有接口，前端只做展示与交互，
         不做任何业务判断（阈值、融合、引用校验都在后端 service 里）。
   ============================================================ */

(function () {
  if (!Auth.require()) return;

  const me = Auth.user() || { username: "", display_name: "", role: "学生" };
  const role = me.role || "学生";

  /* ---------------- 左侧菜单（按角色过滤） ---------------- */
  const MENUS = [
    { key: "chat", label: "智能问答", ico: "💡", roles: ["学生", "教师", "助教", "管理员"] },
    { key: "sessions", label: "历史会话", ico: "🗂", roles: ["学生", "教师", "助教", "管理员"] },
    { key: "documents", label: "我的文档", ico: "📁", roles: ["教师", "助教", "管理员"] },
    { key: "review", label: "知识单元审核", ico: "✅", roles: ["教师", "助教", "管理员"] },
    { key: "users", label: "用户与角色管理", ico: "👥", roles: ["管理员"] },
    { key: "stats", label: "问答统计", ico: "📊", roles: ["教师", "管理员"] }
  ];

  const TITLES = {
    chat: "智能问答",
    sessions: "历史会话",
    documents: "我的文档",
    review: "知识单元审核",
    users: "用户与角色管理",
    stats: "问答统计"
  };

  const view = document.getElementById("view");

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
    const items = MENUS.filter((m) => m.roles.includes(role));
    nav.innerHTML =
      `<div class="nav-group"><div class="nav-group-title">工作台</div>` +
      items
        .map(
          (m) => `
        <div class="nav-item ${m.key === activeKey ? "active" : ""}" data-key="${m.key}">
          <span class="ico">${m.ico}</span><span>${m.label}</span>
        </div>`
        )
        .join("") +
      `</div>`;

    nav.querySelectorAll(".nav-item").forEach((el) => {
      el.addEventListener("click", () => {
        location.hash = `#/${el.dataset.key}`;
      });
    });
  }

  /* ---------------- 小工具：状态标签 / 分页 ---------------- */
  const STATE_TAG = {
    候选: '<span class="tag tag-orange">待审核退回</span>',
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

  /** 渲染分页控件，返回 HTML 字符串 */
  function pagerHtml(meta) {
    const page = meta.page || 1;
    const pages = meta.pages || 0;
    if (pages <= 1) {
      return `<div class="pager"><span class="info">共 ${meta.total || 0} 条</span></div>`;
    }
    const btns = [];
    btns.push(`<button ${page <= 1 ? "disabled" : ""} data-page="${page - 1}">上一页</button>`);
    for (let i = 1; i <= pages; i++) {
      if (i === 1 || i === pages || Math.abs(i - page) <= 1) {
        btns.push(`<button class="${i === page ? "active" : ""}" data-page="${i}">${i}</button>`);
      } else if (Math.abs(i - page) === 2) {
        btns.push(`<span class="muted">…</span>`);
      }
    }
    btns.push(`<button ${page >= pages ? "disabled" : ""} data-page="${page + 1}">下一页</button>`);
    return `<div class="pager"><span class="info">共 ${meta.total || 0} 条</span>${btns.join("")}</div>`;
  }

  /* ==========================================================
     页面一：智能问答（图1）
     ========================================================== */
  const chatState = {
    sessionId: null,
    messages: [],
    citations: [],
    streaming: false
  };

  function pageChat(sessionId) {
    chatState.sessionId = sessionId || null;
    chatState.messages = [];
    chatState.citations = [];
    chatState.streaming = false;

    view.innerHTML = `
      <div class="chat-layout">
        <section class="chat-main">
          <div class="chat-toolbar">
            <span class="kicker">软件工程 · 课程知识库</span>
            <button class="pill" data-q="软件测试的目的是什么？">软件测试目的</button>
            <button class="pill" data-q="黑盒测试与白盒测试有什么区别？">黑盒/白盒区别</button>
            <button class="pill" data-q="等价类划分怎么用？">等价类划分</button>
            <button class="pill" data-q="什么是持续集成？">持续集成</button>
            <div class="spacer"></div>
            <button class="btn btn-sm" id="btn-new-session">＋ 新会话</button>
          </div>

          <div class="chat-scroll" id="chat-scroll"></div>

          <div class="chat-quick">
            <button class="pill" data-q="软件工程课程考核方式是什么？">考核方式</button>
            <button class="pill" data-q="什么是回归测试？">回归测试</button>
            <button class="pill" data-q="单元测试和集成测试的区别？">单元/集成测试</button>
          </div>

          <div class="chat-input-card">
            <textarea class="chat-input" id="chat-input" rows="1"
              placeholder="请输入课程相关问题，例如：考核方式是什么？"></textarea>
            <button class="btn btn-primary" id="btn-send">发送</button>
          </div>
        </section>

        <aside class="cite-panel">
          <div class="cite-panel-head">
            <b>引用来源</b>
            <span class="dots">···</span>
          </div>
          <div class="cite-list" id="cite-list">
            <div class="empty">提问后这里显示答案引用的课件片段</div>
          </div>
        </aside>
      </div>`;

    const scroll = document.getElementById("chat-scroll");
    const input = document.getElementById("chat-input");

    // 欢迎语
    scroll.innerHTML = `
      <div class="msg-row">
        <div class="msg-avatar">🤖</div>
        <div class="bubble">
          你好，我是《软件工程》课程知识库助手。答案会从课程课件里检索，并标注引用来源；
          如果课件里没有依据，我会直接告诉你“没有找到足够依据”而不是编造。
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
    document.getElementById("btn-new-session").addEventListener("click", () => {
      chatState.sessionId = null;
      pageChat(null);
    });

    // 从历史会话进入时，加载已有消息
    if (chatState.sessionId) loadHistory(chatState.sessionId);
    else input.focus();
  }

  /** 加载某会话的历史消息 */
  async function loadHistory(sessionId) {
    try {
      const list = await api(`/sessions/${sessionId}/messages?page=1&size=50`);
      const scroll = document.getElementById("chat-scroll");
      if (!scroll) return;
      (list || []).forEach((msg) => {
        const isUser = msg.role === "用户" || msg.role === "user";
        appendBubble(msg.content, isUser, null);
      });
    } catch (err) {
      UI.toast(err.message, "error");
    }
  }

  /** 追加一条气泡，返回元素 */
  function appendBubble(content, isUser, extra) {
    const scroll = document.getElementById("chat-scroll");
    const row = document.createElement("div");
    row.className = `msg-row ${isUser ? "me" : ""}`;
    row.innerHTML = `
      <div class="msg-avatar">${isUser ? "我" : "🤖"}</div>
      <div class="bubble"></div>`;
    const bubble = row.querySelector(".bubble");
    if (isUser) bubble.textContent = content;
    else bubble.innerHTML = UI.renderAnswer(content);
    scroll.appendChild(row);
    scroll.scrollTop = scroll.scrollHeight;
    return { row, bubble };
  }

  /** 渲染右侧引用来源面板 */
  function renderCitations(citations) {
    const box = document.getElementById("cite-list");
    if (!box) return;
    if (!citations || citations.length === 0) {
      box.innerHTML = `<div class="empty">本题没有引用课件片段（或证据不足被拒答）</div>`;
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
          <a href="javascript:void(0)" onclick="alert('原文定位：文档 #${c.document_id}${c.page_no ? " 第 " + c.page_no + " 页" : ""}\\n锚点：${UI.esc(c.anchor || "-")}')">查看原文</a>
        </div>
      </div>`
      )
      .join("");
  }

  /** 发送问题（流式） */
  async function sendQuestion(question) {
    const text = (question || "").trim();
    if (!text || chatState.streaming) return;

    const input = document.getElementById("chat-input");
    if (input) {
      input.value = "";
      input.style.height = "auto";
    }

    chatState.streaming = true;
    chatState.citations = [];
    appendBubble(text, true, null);

    const { bubble } = appendBubble("", false, null);
    bubble.textContent = "正在检索课件…";

    let answer = "";
    const btnSend = document.getElementById("btn-send");
    if (btnSend) btnSend.disabled = true;

    try {
      await streamChat(
        { question: text, sessionId: chatState.sessionId },
        {
          onToken(tok) {
            answer += typeof tok === "string" ? tok : tok && tok.text ? tok.text : "";
            bubble.innerHTML = UI.renderAnswer(answer);
            // 流式输出时保持滚动到底部，避免用户看不到最新内容
            const scrollBox = document.getElementById("chat-scroll");
            if (scrollBox) scrollBox.scrollTop = scrollBox.scrollHeight;
          },
          onCitation(c) {
            chatState.citations.push(c);
            renderCitations(chatState.citations);
          },
          onDone(result) {
            if (result && result.session_id) chatState.sessionId = result.session_id;
            if (result && Array.isArray(result.citations) && result.citations.length) {
              chatState.citations = result.citations;
              renderCitations(chatState.citations);
            }
            if (!answer && result && result.answer) {
              answer = result.answer;
              bubble.innerHTML = UI.renderAnswer(answer);
            }
            const meta = [];
            if (result && result.decision) meta.push(`判定：${result.decision}`);
            if (result && typeof result.max_score === "number") meta.push(`最高分：${result.max_score.toFixed(2)}`);
            if (result && result.degraded) meta.push("已降级（索引不可用，仅关键词检索）");
            if (meta.length) {
              const line = document.createElement("div");
              line.className = "decision-line";
              line.textContent = meta.join("　|　");
              bubble.appendChild(line);
            }
            if (chatState.citations.length === 0 && result && Array.isArray(result.citations)) {
              renderCitations(result.citations);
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
     ========================================================== */
  async function pageSessions() {
    view.innerHTML = `
      <div class="page"><div class="page-pad">
        <div class="session-list" id="session-list"><div class="empty">加载中…</div></div>
      </div></div>`;

    try {
      const list = await api("/sessions?page=1&size=50");
      const box = document.getElementById("session-list");
      if (!list || list.length === 0) {
        box.innerHTML = `<div class="empty">还没有会话，去「智能问答」问一个问题就会自动创建</div>`;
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
          <span class="tag tag-blue">继续对话</span>
        </div>`
        )
        .join("");
      box.querySelectorAll(".session-item").forEach((el) => {
        el.addEventListener("click", () => {
          location.hash = `#/chat?session=${el.dataset.id}`;
        });
      });
    } catch (err) {
      document.getElementById("session-list").innerHTML = `<div class="empty">加载失败：${UI.esc(err.message)}</div>`;
    }
  }

  /* ==========================================================
     页面三：我的文档（教师/管理员）
     ========================================================== */
  async function pageDocuments() {
    view.innerHTML = `
      <div class="page"><div class="page-pad">
        <div class="panel-head" style="padding:0 0 14px;border:none">
          <div class="spacer"></div>
          <input class="input" id="doc-file" type="file" accept="application/pdf"
                 style="width:220px;height:34px;padding:5px 8px" />
          <button class="btn btn-primary btn-sm" id="btn-upload">上传并解析</button>
        </div>
        <div class="table-wrap">
          <table class="data">
            <thead><tr>
              <th class="num">#</th><th>文档标题</th><th>文件名</th><th>页数</th>
              <th>切片</th><th>类型</th><th>状态</th><th>上传时间</th><th>操作</th>
            </tr></thead>
            <tbody id="doc-body"><tr><td colspan="9" class="empty">加载中…</td></tr></tbody>
          </table>
        </div>
      </div></div>`;

    await reloadDocuments();

    document.getElementById("btn-upload").addEventListener("click", async () => {
      const fileInput = document.getElementById("doc-file");
      if (!fileInput.files || !fileInput.files[0]) return UI.toast("请先选择一个 PDF 文件", "error");
      const fd = new FormData();
      fd.append("file", fileInput.files[0]);
      fd.append("doc_type", "课件");
      try {
        UI.toast("上传中，解析需要几秒…");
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
        body.innerHTML = `<tr><td colspan="9" class="empty">还没有文档，点右上角上传一份课件 PDF</td></tr>`;
        return;
      }
      body.innerHTML = items
        .map(
          (d, i) => `
        <tr>
          <td class="num">${i + 1}</td>
          <td>${UI.esc(d.title)}</td>
          <td class="muted">${UI.esc(d.filename)}</td>
          <td>${d.page_count || 0}</td>
          <td>${d.chunk_count || 0}</td>
          <td>${UI.esc(d.doc_type)}</td>
          <td>${d.status === "已解析" ? '<span class="tag tag-green">已解析</span>' : `<span class="tag tag-gray">${UI.esc(d.status)}</span>`}</td>
          <td class="muted">${UI.time(d.created_at)}</td>
          <td>
            <button class="link-btn" data-reindex="${d.id}">重建索引</button>
            <button class="link-btn danger" data-del="${d.id}">删除</button>
          </td>
        </tr>`
        )
        .join("");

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
          if (!confirm("删除该文档会同时清掉切片、引用与向量，确定吗？")) return;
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

  /* ==========================================================
     页面四：知识单元审核（图2）
     ========================================================== */
  const reviewState = { state: "待审核", items: [], selectedId: null };

  async function pageReview() {
    view.innerHTML = `
      <div class="page">
        <div class="panel-head">
          <div class="tabs" id="review-tabs">
            <button class="tab active" data-state="待审核">待审核</button>
            <button class="tab" data-state="已发布">已发布</button>
            <button class="tab" data-state="候选">已驳回</button>
            <button class="tab" data-state="已失效">已失效</button>
          </div>
          <div class="spacer"></div>
          <button class="btn btn-sm" id="btn-export">导出</button>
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
            <h5>知识内容</h5>
            <p id="review-content">请在上方列表点击一行查看内容</p>
          </div>
          <div>
            <div class="detail-box" style="max-height:150px">
              <h5>驳回意见</h5>
              <textarea class="textarea" id="review-reason" placeholder="退回必须填写理由，例如：摘要与课件不符，请重新抽取"></textarea>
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
      loadReviewUnits();
    });

    document.getElementById("btn-export").addEventListener("click", () => {
      const rows = reviewState.items.map((u) =>
        [u.id, u.name, u.chapter || "", u.page_no, u.state, u.element_score].join(",")
      );
      const csv = "id,标题,章节,页码,状态,要素分\n" + rows.join("\n");
      const url = URL.createObjectURL(new Blob(["\ufeff" + csv], { type: "text/csv;charset=utf-8" }));
      const a = document.createElement("a");
      a.href = url;
      a.download = `知识单元_${reviewState.state}.csv`;
      a.click();
      URL.revokeObjectURL(url);
    });

    document.getElementById("btn-approve").addEventListener("click", () => doReview(true));
    document.getElementById("btn-reject").addEventListener("click", () => doReview(false));

    await loadReviewUnits();
  }

  async function loadReviewUnits() {
    const body = document.getElementById("review-body");
    body.innerHTML = `<tr><td colspan="8" class="empty">加载中…</td></tr>`;
    try {
      const page = await api(
        `/knowledge/units?state=${encodeURIComponent(reviewState.state)}&page=1&size=50`
      );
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
          <td><button class="link-btn" data-view="${u.id}">查看</button></td>
        </tr>`
        )
        .join("");

      body.querySelectorAll("tr[data-id]").forEach((tr) => {
        tr.addEventListener("click", () => selectUnit(Number(tr.dataset.id)));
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
      ? `${unit.name}\n\n${unit.summary || "（该单元没有摘要）"}\n\n锚点：${unit.anchor || "-"}　页码：${unit.page_no || 0}`
      : "";
  }

  async function doReview(approve) {
    if (!reviewState.selectedId) return UI.toast("请先在列表中选择一个知识单元", "error");
    const reason = document.getElementById("review-reason").value.trim();
    if (!approve && !reason) return UI.toast("退回必须填写理由", "error");

    try {
      const result = await api("/knowledge/units/review", {
        method: "POST",
        body: { unit_ids: [reviewState.selectedId], approve, reason: approve ? null : reason }
      });
      UI.toast(`操作成功：${result.count} 条 → ${result.target_state}`, "success");
      reviewState.selectedId = null;
      document.getElementById("review-reason").value = "";
      document.getElementById("review-content").textContent = "请在上方列表点击一行查看内容";
      await loadReviewUnits();
    } catch (err) {
      UI.toast(err.message, "error");
    }
  }

  /* ==========================================================
     页面五：用户与角色管理（图4，仅管理员）
     ========================================================== */
  const userState = { page: 1, size: 10, keyword: "", role: "" };

  async function pageUsers() {
    view.innerHTML = `
      <div class="page"><div class="page-pad">
        <div class="stat-grid" id="user-stats"></div>

        <div class="panel-head" style="padding:0 0 14px;border:none">
          <input class="input" id="user-keyword" placeholder="搜索用户名 / 姓名" style="width:220px" />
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
              <button class="link-btn danger" data-toggle="${u.id}" data-active="${u.is_active}">
                ${u.is_active ? "停用" : "启用"}</button>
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
            await api(`/users/${btn.dataset.toggle}`, {
              method: "PATCH",
              body: { is_active: !active }
            });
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

  /** 新增 / 编辑用户弹窗；user 为 null 表示新增 */
  function openUserModal(user) {
    const isEdit = !!user;
    const mask = document.createElement("div");
    mask.className = "modal-mask";
    mask.innerHTML = `
      <div class="modal">
        <h3>${isEdit ? "编辑用户" : "新增用户"}</h3>
        ${isEdit ? "" : `
        <div class="field"><label>用户名 / 学号</label><input class="input" id="m-username" /></div>
        <div class="field"><label>初始密码（至少 6 位）</label><input class="input" id="m-password" type="password" /></div>`}
        <div class="field"><label>姓名</label><input class="input" id="m-name" value="${isEdit ? UI.esc(user.display_name || "") : ""}" /></div>
        <div class="field"><label>角色</label>
          <select class="select" id="m-role">
            ${["学生", "教师", "助教", "管理员"]
              .map((r) => `<option ${isEdit && user.role === r ? "selected" : ""}>${r}</option>`)
              .join("")}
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
      const role = mask.querySelector("#m-role").value;
      const name = mask.querySelector("#m-name").value.trim();
      const dept = mask.querySelector("#m-dept").value.trim();
      try {
        if (isEdit) {
          await api(`/users/${user.id}`, {
            method: "PATCH",
            body: { role, display_name: name || null, dept: dept || null }
          });
          UI.toast("已保存", "success");
        } else {
          const username = mask.querySelector("#m-username").value.trim();
          const password = mask.querySelector("#m-password").value;
          if (!username || !password) return UI.toast("用户名与密码必填", "error");
          await api("/users", {
            method: "POST",
            body: { username, password, display_name: name || username, role, dept }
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

  /** 重置密码：弹窗输入两次 */
  function resetPassword(userId) {
    const pwd = prompt("请输入新密码（至少 6 位）：");
    if (!pwd) return;
    api(`/users/${userId}/reset-password`, { method: "POST", body: { new_password: pwd } })
      .then(() => UI.toast("密码已重置", "success"))
      .catch((err) => UI.toast(err.message, "error"));
  }

  /* ==========================================================
     页面六：问答统计（占位，后端 /assessment/dashboard 可继续接）
     ========================================================== */
  function pageStats() {
    view.innerHTML = `
      <div class="page"><div class="page-pad">
        <div class="card" style="padding:28px">
          <h3 style="margin-top:0">问答统计（演示占位）</h3>
          <p class="muted">
            后端已有 <code>/api/v1/assessment/dashboard</code> 接口，可以直接在这里接趋势图。
            当前版本先给出占位页，避免前端引入图表库依赖。
          </p>
          <p class="muted">想看真实数据可以先打开 <a href="/docs" target="_blank">/docs</a> 调该接口。</p>
        </div>
      </div></div>`;
  }

  /* ==========================================================
     路由
     ========================================================== */
  function parseHash() {
    const raw = (location.hash || "#/chat").replace(/^#\/?/, "");
    const [pathPart, queryPart] = raw.split("?");
    const params = new URLSearchParams(queryPart || "");
    return { key: pathPart || "chat", params };
  }

  function route() {
    const { key, params } = parseHash();
    const allowed = MENUS.filter((m) => m.roles.includes(role)).map((m) => m.key);
    const page = allowed.includes(key) ? key : allowed[0] || "chat";

    document.getElementById("page-title").textContent = TITLES[page] || "工作台";
    paintNav(page);

    if (page === "chat") pageChat(params.get("session") ? Number(params.get("session")) : null);
    else if (page === "sessions") pageSessions();
    else if (page === "documents") pageDocuments();
    else if (page === "review") pageReview();
    else if (page === "users") pageUsers();
    else pageStats();
  }

  /* ---------------- 顶栏按钮 ---------------- */
  document.getElementById("logout").addEventListener("click", () => {
    Auth.clear();
    location.replace("index.html");
  });
  document.getElementById("btn-docs").addEventListener("click", () => window.open("/docs", "_blank"));
  document.getElementById("btn-refresh").addEventListener("click", route);
  document.getElementById("top-search").addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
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
    }
  });

  /* ---------------- 启动 ---------------- */
  paintUser();
  window.addEventListener("hashchange", route);
  route();
})();
