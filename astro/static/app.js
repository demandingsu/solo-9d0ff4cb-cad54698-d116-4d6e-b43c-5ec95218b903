/* 亮斑甄别台前端交互：
 * 1) 新建页：动态照片/亮斑行、48 总数计数、按共同候选来源的每组 ≤16 预检、
 *    示例数据填充、字段名重排（服务端校验为最终依据）；
 * 2) 结果页：
 *    - 待查坏点「对照两套完整解释」：fetch /api/analyses/<id>/compare 渲染
 *      「用该点 / 不用该点」两套完整最简解释（组外来源一致）；
 *    - 标记表单走 fetch + JSON：成功后就地用最新详情 HTML 重绘清单，
 *      已打开的对照按新标记重新取数更新；该点不再待查则收起对照并高亮新判定；
 *    - 409 冲突时只显示退回横幅，不替换清单、不动对照（原清单与对照保留）；
 *    - 撤销/清除标记同样走就地刷新；无 JS 时全部回退为整页表单/链接。
 */
(function () {
  "use strict";

  var MAX_TOTAL_SPOTS = 48;
  var MAX_GROUP_SPOTS = 16;

  function esc(text) {
    return String(text == null ? "" : text)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function fmtInt(value) {
    var n = Number(value);
    return Number.isFinite(n) ? n.toLocaleString("en-US") : String(value);
  }

  /* ================= 新建分析表单 ================= */

  var form = document.getElementById("analysis-form");
  var container = document.getElementById("photo-container");

  function spotRowHtml() {
    var tr = document.createElement("tr");
    tr.className = "spot-row";
    tr.innerHTML =
      '<td class="row-idx"></td>' +
      '<td><input class="input spot-x" type="number" step="1" placeholder="x"></td>' +
      '<td><input class="input spot-y" type="number" step="1" placeholder="y"></td>' +
      '<td><button type="button" class="btn btn-danger-ghost btn-small" data-action="remove-spot">删</button></td>';
    return tr;
  }

  function photoCard() {
    var section = document.createElement("section");
    section.className = "photo-card";
    section.setAttribute("data-photo-card", "");
    section.innerHTML =
      '<div class="photo-head">' +
      '  <h3>照片 <span class="photo-idx"></span>' +
      '    <span class="badge badge-first" hidden>首张 · 平移基准 (0,0)</span></h3>' +
      '  <button type="button" class="btn btn-danger-ghost btn-small" data-action="remove-photo">删除照片</button>' +
      '</div>' +
      '<div class="form-grid">' +
      '  <label class="field">照片名称（可选）' +
      '    <input class="input" type="text" data-photo-name maxlength="100" placeholder="如：重拍机位 B"></label>' +
      '  <label class="field">平移 dx（整数）' +
      '    <input class="input" type="number" step="1" data-dx value="0"></label>' +
      '  <label class="field">平移 dy（整数）' +
      '    <input class="input" type="number" step="1" data-dy value="0"></label>' +
      '</div>' +
      '<table class="spots-table">' +
      '  <thead><tr><th style="width:48px">#</th><th>亮斑 x（像素）</th>' +
      '  <th>亮斑 y（像素）</th><th style="width:64px"></th></tr></thead>' +
      '  <tbody class="spot-rows"></tbody>' +
      '</table>' +
      '<button type="button" class="btn btn-small btn-add-spot" data-action="add-spot">＋ 添加亮斑</button>';
    return section;
  }

  function renumber() {
    if (!container) return;
    var cards = container.querySelectorAll("[data-photo-card]");
    cards.forEach(function (card, p) {
      var isFirst = p === 0;
      card.querySelector(".photo-idx").textContent = String(p + 1);
      var firstBadge = card.querySelector(".badge-first");
      if (firstBadge) firstBadge.hidden = !isFirst;
      var removePhoto = card.querySelector("[data-action='remove-photo']");
      if (removePhoto) removePhoto.hidden = isFirst;

      var nameInput = card.querySelector("[data-photo-name]");
      var dxInput = card.querySelector("[data-dx]");
      var dyInput = card.querySelector("[data-dy]");
      if (nameInput) nameInput.setAttribute("name", "photo_" + p + "_name");
      if (dxInput) {
        dxInput.setAttribute("name", "photo_" + p + "_dx");
        dxInput.readOnly = isFirst;
        if (isFirst) dxInput.value = "0";
      }
      if (dyInput) {
        dyInput.setAttribute("name", "photo_" + p + "_dy");
        dyInput.readOnly = isFirst;
        if (isFirst) dyInput.value = "0";
      }

      var rows = card.querySelectorAll(".spot-row");
      rows.forEach(function (row, s) {
        row.querySelector(".row-idx").textContent = String(s + 1);
        row.querySelector(".spot-x").setAttribute("name", "spot_" + p + "_" + s + "_x");
        row.querySelector(".spot-y").setAttribute("name", "spot_" + p + "_" + s + "_y");
      });
    });
    updateCounter();
  }

  function filledSpotCount() {
    if (!container) return 0;
    var n = 0;
    container.querySelectorAll(".spot-row").forEach(function (row) {
      var x = row.querySelector(".spot-x").value.trim();
      var y = row.querySelector(".spot-y").value.trim();
      if (x !== "" && y !== "") n += 1;
    });
    return n;
  }

  function updateCounter() {
    var counter = document.getElementById("spot-counter");
    if (!counter) return;
    var n = filledSpotCount();
    counter.querySelector("strong").textContent = String(n);
    counter.style.color = n > MAX_TOTAL_SPOTS ? "#c92a2a" : "";
  }

  function addSpotRow(card, x, y) {
    var row = spotRowHtml();
    if (x !== undefined) row.querySelector(".spot-x").value = x;
    if (y !== undefined) row.querySelector(".spot-y").value = y;
    card.querySelector(".spot-rows").appendChild(row);
    renumber();
  }

  /* 收集已完整填写且为严格整数的亮斑；返回 {entries, incomplete, invalid}。
     entries 顺序即全局亮斑编号（照片卡顺序 × 行顺序），与服务端一致。 */
  function collectEntries() {
    var entries = [];
    var incomplete = false;
    var invalid = false;
    if (!container) return { entries: entries, incomplete: incomplete, invalid: invalid };
    var intRe = /^[+-]?\d+$/;
    container.querySelectorAll("[data-photo-card]").forEach(function (card, p) {
      var dxRaw = card.querySelector("[data-dx]").value.trim();
      var dyRaw = card.querySelector("[data-dy]").value.trim();
      var dx = intRe.test(dxRaw) ? parseInt(dxRaw, 10) : 0;
      var dy = intRe.test(dyRaw) ? parseInt(dyRaw, 10) : 0;
      if (p === 0) { dx = 0; dy = 0; }
      card.querySelectorAll(".spot-row").forEach(function (row) {
        var xRaw = row.querySelector(".spot-x").value.trim();
        var yRaw = row.querySelector(".spot-y").value.trim();
        if (xRaw === "" && yRaw === "") return;
        if (xRaw === "" || yRaw === "") { incomplete = true; return; }
        if (!intRe.test(xRaw) || !intRe.test(yRaw)) { invalid = true; return; }
        entries.push({ p: p, dx: dx, dy: dy, x: parseInt(xRaw, 10), y: parseInt(yRaw, 10) });
      });
    });
    return { entries: entries, incomplete: incomplete, invalid: invalid };
  }

  function vkey(kind, x, y) { return kind + ":" + x + ":" + y; }

  /* 并查集按共同候选来源分组，返回与 solver.build_groups 同口径的组列表。 */
  function analyzeGroups(entries) {
    var parent = {};
    function ensure(k) { if (!(k in parent)) parent[k] = k; }
    function find(k) {
      if (parent[k] !== k) parent[k] = find(parent[k]);
      return parent[k];
    }
    function union(a, b) {
      ensure(a); ensure(b);
      var ra = find(a), rb = find(b);
      if (ra !== rb) parent[rb] = ra;
    }
    var incidence = {};
    entries.forEach(function (e, i) {
      var dk = vkey("D", e.x, e.y);
      var sk = vkey("S", e.x - e.dx, e.y - e.dy);
      union(dk, sk);
      incidence[dk] = (incidence[dk] || 0) + 1;
      incidence[sk] = (incidence[sk] || 0) + 1;
      e._dk = dk; e._sk = sk;
    });
    var roots = {};
    entries.forEach(function (e, i) {
      var root = find(e._dk);
      if (!roots[root]) roots[root] = { minIndex: i, indices: [], vertices: {} };
      var g = roots[root];
      g.indices.push(i);
      g.vertices[e._dk] = true;
      g.vertices[e._sk] = true;
    });
    var groups = Object.keys(roots).map(function (r) { return roots[r]; });
    groups.sort(function (a, b) { return a.minIndex - b.minIndex; });
    groups.forEach(function (g, gi) {
      g.gid = gi + 1;
      g.spotCount = g.indices.length;
      var hubs = Object.keys(g.vertices)
        .map(function (k) { return { key: k, count: incidence[k] || 1 }; })
        .filter(function (h) { return h.count >= 2; })
        .sort(function (a, b) { return b.count - a.count || a.key.localeCompare(b.key); });
      g.hub = hubs.length ? hubs[0] : null;
      g.numbers = g.indices.map(function (i) { return "#" + (i + 1); });
    });
    return groups;
  }

  function groupLimitMessage(g) {
    var hubText = "";
    if (g.hub) {
      var parts = g.hub.key.split(":"); // [kind, x, y]
      hubText = "，共同候选来源如 " + (parts[0] === "D" ? "坏点 D" : "星点 S") +
        "@(" + parts[1] + "," + parts[2] + ")";
    }
    return "第 " + g.gid + " 组（沿共同候选来源连成，含 " + g.spotCount +
      " 个亮斑：" + g.numbers.join("、") + hubText +
      "）超过每组 " + MAX_GROUP_SPOTS + " 个的上限，请把该组拆成更小的组后再提交。";
  }

  if (form && container) {
    renumber();

    container.addEventListener("click", function (event) {
      var btn = event.target.closest("[data-action]");
      if (!btn || !container.contains(btn)) return;
      var action = btn.getAttribute("data-action");
      var card = btn.closest("[data-photo-card]");

      if (action === "add-spot" && card) {
        if (filledSpotCount() >= MAX_TOTAL_SPOTS) {
          window.alert("每份分析至多录入 " + MAX_TOTAL_SPOTS + " 个亮斑（已填坐标的行）。");
          return;
        }
        addSpotRow(card);
      } else if (action === "remove-spot") {
        var row = btn.closest(".spot-row");
        if (row) row.remove();
        renumber();
      } else if (action === "remove-photo" && card) {
        card.remove();
        renumber();
      }
    });

    container.addEventListener("input", function (event) {
      if (event.target.classList.contains("spot-x") ||
          event.target.classList.contains("spot-y")) {
        updateCounter();
      }
    });

    var addPhotoBtn = document.getElementById("add-photo");
    if (addPhotoBtn) {
      addPhotoBtn.addEventListener("click", function () {
        var card = photoCard();
        container.appendChild(card);
        addSpotRow(card);
        addSpotRow(card);
        renumber();
        card.querySelector("[data-dx]").focus();
      });
    }

    var demoBtn = document.getElementById("fill-demo");
    if (demoBtn) {
      demoBtn.addEventListener("click", function () {
        container.innerHTML = "";
        var demo = [
          { name: "首张 · 基准", dx: 0, dy: 0, spots: [[120, 80], [300, 200]] },
          { name: "重拍 02（平移 10,-5）", dx: 10, dy: -5, spots: [[120, 80], [310, 195], [500, 500]] },
          { name: "重拍 03（平移 -4,2）", dx: -4, dy: 2, spots: [[120, 80], [296, 202]] }
        ];
        demo.forEach(function (p) {
          var card = photoCard();
          card.querySelector("[data-photo-name]").value = p.name;
          card.querySelector("[data-dx]").value = String(p.dx);
          card.querySelector("[data-dy]").value = String(p.dy);
          container.appendChild(card);
          p.spots.forEach(function (pt) { addSpotRow(card, pt[0], pt[1]); });
        });
        renumber();
        window.scrollTo({ top: 0, behavior: "smooth" });
      });
    }

    form.addEventListener("submit", function (event) {
      renumber();
      var collected = collectEntries();
      var n = collected.entries.length;
      if (n === 0 && !collected.incomplete) {
        event.preventDefault();
        window.alert("请至少填写 1 个亮斑的 x、y 整数坐标。");
        return;
      }
      // 坐标不完整/非整数时交给服务端返回明确校验页，不在前端拦截。
      if (collected.incomplete || collected.invalid) return;

      if (n > MAX_TOTAL_SPOTS) {
        event.preventDefault();
        window.alert("亮斑总数 " + n + " 超过整份分析上限 " + MAX_TOTAL_SPOTS +
          " 个，请删减后提交（本次不会创建分析）。");
        return;
      }
      var groups = analyzeGroups(collected.entries);
      var bad = groups.filter(function (g) { return g.spotCount > MAX_GROUP_SPOTS; });
      if (bad.length) {
        event.preventDefault();
        window.alert(bad.map(groupLimitMessage).join("\n\n") +
          "\n\n整份分析不会提交入库，请拆分后重试。");
      }
    });
  }

  /* ================= 结果页：冲突横幅 ================= */

  function showConflictBanner(conflict, attempted) {
    var slot = document.getElementById("conflict-banner-slot");
    if (!slot) {
      window.alert(conflict && conflict.message ? conflict.message : "标记被退回。");
      return;
    }
    var box = document.createElement("div");
    box.className = "flash flash-error conflict-box js-conflict";
    box.setAttribute("role", "alert");
    var attemptText = attempted
      ? "本次标记（" + attempted.source_kind + "@(" + attempted.source_x + "," +
        attempted.source_y + ") 设为「" +
        (attempted.decision === "required" ? "必用" : "排除") + "」）未写入。"
      : "本次标记未写入。";
    box.innerHTML =
      '<h2>⚠ 标记已退回，原清单与对照保留</h2>' +
      '<p></p><p class="muted"></p>';
    box.querySelector("p").textContent = conflict && conflict.message
      ? conflict.message : "该标记会使某个亮斑失去全部解释。";
    box.querySelector("p.muted").textContent =
      attemptText + " 页面仍展示退回前已生效标记下的清单与已打开的对照，可调整标记后重试。";
    slot.innerHTML = "";
    slot.appendChild(box);
    box.scrollIntoView({ behavior: "smooth", block: "start" });
  }

  /* ================= 结果页：两套解释对照 ================= */

  var detailView = document.getElementById("detail-view");
  var activeCompare = null; // {kind,x,y}
  if (detailView) {
    var initialPanel = document.getElementById("compare-panel");
    if (initialPanel && initialPanel.getAttribute("data-cmp-kind")) {
      activeCompare = {
        kind: initialPanel.getAttribute("data-cmp-kind"),
        x: parseInt(initialPanel.getAttribute("data-cmp-x"), 10),
        y: parseInt(initialPanel.getAttribute("data-cmp-y"), 10)
      };
    }
  }

  function analysisId() {
    return detailView ? detailView.getAttribute("data-analysis-id") : null;
  }

  function compareUrl(key) {
    return "/api/analyses/" + analysisId() + "/compare?kind=" + encodeURIComponent(key.kind) +
      "&x=" + encodeURIComponent(key.x) + "&y=" + encodeURIComponent(key.y);
  }

  function chipHtml(s, extraClass) {
    var cls = "cover-chip cover-" + s.kind;
    if (s.diff === "only_a") cls += " chip-diff chip-only-a";
    if (s.diff === "only_b") cls += " chip-diff chip-only-b";
    if (extraClass) cls += " " + extraClass;
    var tag = s.is_point ? '<span class="chip-point-tag">选定点</span>' : "";
    return '<span class="' + cls + '" data-cmp-key="' + esc(s.key[0] + ":" + s.key[1] + ":" + s.key[2]) + '">' +
      esc((s.kind === "D" ? "坏点" : "星点") + "@(" + s.x + "," + s.y + ")") + tag + "</span>";
  }

  function chipsHtml(list) {
    return '<div class="cover-chips">' + list.map(function (s) { return chipHtml(s); }).join("") + "</div>";
  }

  function renderCompare(c) {
    var slot = document.getElementById("compare-slot");
    if (!slot) return;
    var group = c.group;
    var html =
      '<section class="card compare-panel" id="compare-panel" data-cmp-kind="' + esc(c.point.kind) +
        '" data-cmp-x="' + esc(c.point.x) + '" data-cmp-y="' + esc(c.point.y) + '">' +
        '<header class="compare-head"><div class="compare-title">' +
        "<h2>🔀 两套完整最简解释对照：" + esc(c.point.label) + "</h2>" +
        '<p class="muted compare-meta">所在组：第 ' + esc(group.gid) + ' 组 · ' +
          esc(group.spot_count) + " 个亮斑（" + esc((group.spot_numbers || []).map(function (n) { return "#" + n; }).join("、")) +
          "）· 当前标记下最少 <strong>" + esc(c.min_sources) + "</strong> 个来源 · " +
          "全局最简解释 <strong>" + fmtInt(c.n_explanations) + "</strong> 套 · " +
          "该点票数 <strong>" + fmtInt(c.votes) + "/" + fmtInt(c.total_covers) + "</strong></p>" +
        "</div>" +
        '<button type="button" class="btn btn-ghost btn-small" data-compare-close>收起对照</button></header>' +
        '<div class="compare-rule">下面两套都是<strong>符合当前全部标记</strong>的完整最简解释；' +
          "只有「" + esc(group.description) + "」这一组内的选择不同，" +
          "<strong>选定点所在组之外的来源在两套中完全一致</strong>。计数与选取均按连通组分别计算，" +
          "不展开各组解释的跨组组合。</div>" +
        '<div class="compare-cols">' +
          '<article class="compare-col compare-use"><h3 class="compare-col-h">方案 A · 一套<strong>使用</strong>该坏点的解释 ' +
            '<span class="pill pill-recommended">含 ' + esc(c.point.label) + "</span></h3>" +
            chipsHtml(c.with.sources) +
            '<p class="compare-size muted">完整解释共 ' + c.with.size + " 个来源，覆盖全部 " + c.n_spots + " 个亮斑。</p></article>" +
          '<article class="compare-col compare-skip"><h3 class="compare-col-h">方案 B · 一套<strong>不使用</strong>该坏点的解释 ' +
            '<span class="pill pill-pending">不含 ' + esc(c.point.label) + "</span></h3>" +
            chipsHtml(c.without.sources) +
            '<p class="compare-size muted">完整解释共 ' + c.without.size + " 个来源，覆盖全部 " + c.n_spots + " 个亮斑。</p></article>" +
        "</div>" +
        '<div class="compare-shared"><h3>✅ 组外保持一致的来源（两套完全相同，共 ' + c.outside_shared.length + " 个）</h3>" +
          (c.outside_shared.length ? chipsHtml(c.outside_shared) : '<p class="muted">该选定点本身就在唯一的组中，没有组外来源。</p>') +
        "</div>" +
        ((c.only_with.length || c.only_without.length || c.inside_shared.length)
          ? '<details class="compare-diff"><summary>本组内差异明细（含本组共用来源）</summary>' +
            '<div class="compare-diff-grid">' +
              '<div><h4>仅方案 A 使用（' + c.only_with.length + "）</h4>" +
                (c.only_with.length ? chipsHtml(c.only_with) : '<span class="muted">无</span>') + "</div>" +
              '<div><h4>仅方案 B 使用（' + c.only_without.length + "）</h4>" +
                (c.only_without.length ? chipsHtml(c.only_without) : '<span class="muted">无</span>') + "</div>" +
              '<div><h4>本组两套都保留（' + c.inside_shared.length + "）</h4>" +
                (c.inside_shared.length ? chipsHtml(c.inside_shared) : '<span class="muted">无</span>') + "</div>" +
            "</div></details>"
          : "") +
      "</section>";
    slot.innerHTML = html;
    var panel = document.getElementById("compare-panel");
    if (panel) panel.scrollIntoView({ behavior: "smooth", block: "start" });
  }

  function showCompareCollapsed(c) {
    var slot = document.getElementById("compare-slot");
    if (slot) {
      slot.innerHTML = "";
      var note = document.createElement("div");
      note.className = "flash flash-ok compare-collapsed";
      note.setAttribute("role", "status");
      note.textContent = "对照已收起：" + c.point.label + " 当前判定为「" + c.status_label +
        "」（" + fmtInt(c.votes) + "/" + fmtInt(c.total_covers) +
        "），该点已不再是待查坏点；上方清单与统计已按新判定更新。";
      slot.appendChild(note);
    }
    var card = document.querySelector(
      '[data-source-key="' + c.point.kind + ':' + c.point.x + ':' + c.point.y + '"]'
    );
    if (card) {
      card.classList.add("source-flash");
      card.scrollIntoView({ behavior: "smooth", block: "center" });
      window.setTimeout(function () { card.classList.remove("source-flash"); }, 4200);
    }
  }

  function applyCompareData(data) {
    if (data && data.ok && data.pending) {
      renderCompare(data);
    } else if (data && data.ok && data.pending === false) {
      activeCompare = null;
      showCompareCollapsed(data);
    } else {
      window.alert((data && data.error) || "对照数据加载失败。");
    }
  }

  function fetchCompare(key) {
    return fetch(compareUrl(key), { headers: { "Accept": "application/json" } })
      .then(function (resp) {
        return resp.json().then(function (data) { return { status: resp.status, data: data }; })
          .catch(function () { return { status: resp.status, data: null }; });
      })
      .then(function (out) {
        if (out.status === 200 && out.data) {
          applyCompareData(out.data);
        } else {
          window.alert((out.data && out.data.error) || "对照加载失败，请稍后重试。");
        }
      })
      .catch(function () { window.alert("网络错误，对照未加载。"); });
  }

  function openCompare(key) {
    activeCompare = key;
    var slot = document.getElementById("compare-slot");
    if (slot) {
      slot.innerHTML = '<div class="card compare-loading">正在按当前标记计算两套完整最简解释…</div>';
    }
    fetchCompare(key);
  }

  /* 用服务端最新详情 HTML 就地替换 #detail-view（清单/统计/标记表全部更新）。 */
  function swapDetailHtml(htmlText) {
    var doc = new DOMParser().parseFromString(htmlText, "text/html");
    var fresh = doc.getElementById("detail-view");
    var current = document.getElementById("detail-view");
    if (!fresh || !current) throw new Error("detail-view not found");
    current.replaceWith(fresh);
    detailView = document.getElementById("detail-view");
    return detailView;
  }

  function refreshDetailAndCompare() {
    return fetch(window.location.pathname, {
      headers: { "Accept": "text/html" },
      credentials: "same-origin"
    })
      .then(function (resp) { return resp.text(); })
      .then(function (htmlText) {
        swapDetailHtml(htmlText);
        if (activeCompare) {
          var key = activeCompare;
          return fetchCompare(key);
        }
        return null;
      })
      .catch(function () {
        window.location.reload();
      });
  }

  /* 对照按钮 / 收起按钮（事件委托，DOM 被整体替换后仍有效）。 */
  document.addEventListener("click", function (event) {
    var cmpBtn = event.target.closest ? event.target.closest("[data-compare-key]") : null;
    if (cmpBtn) {
      event.preventDefault();
      openCompare({
        kind: cmpBtn.getAttribute("data-cmp-kind"),
        x: parseInt(cmpBtn.getAttribute("data-cmp-x"), 10),
        y: parseInt(cmpBtn.getAttribute("data-cmp-y"), 10)
      });
      return;
    }
    var closeBtn = event.target.closest ? event.target.closest("[data-compare-close]") : null;
    if (closeBtn) {
      event.preventDefault();
      var slot = document.getElementById("compare-slot");
      if (slot) slot.innerHTML = "";
      activeCompare = null;
    }
  });

  /* ================= 结果页：标记 / 撤销 / 清除 ================= */

  document.addEventListener("submit", function (event) {
    // 行内 onsubmit="return confirm(...)" 取消时会标记 defaultPrevented，直接放行。
    if (event.defaultPrevented) return;

    var markForm = event.target.closest ? event.target.closest(".mark-form") : null;
    if (markForm) {
      event.preventDefault();

      var formData = new FormData(markForm);
      // new FormData(form) 不会自动带上被点击的提交按钮；手动补 decision。
      var submitter = event.submitter;
      if (submitter && submitter.name) {
        formData.append(submitter.name, submitter.value || "");
      }

      fetch(markForm.action, {
        method: "POST",
        body: formData,
        headers: { "Accept": "application/json" }
      })
        .then(function (resp) {
          return resp.json().then(function (data) {
            return { status: resp.status, data: data };
          }).catch(function () {
            return { status: resp.status, data: null };
          });
        })
        .then(function (out) {
          if (out.status >= 200 && out.status < 300 && out.data && out.data.ok) {
            // 标记生效：清单就地更新；若对照开着则按新清单重新取对照。
            refreshDetailAndCompare();
            return;
          }
          if (out.status === 409 && out.data && out.data.conflict) {
            // 冲突退回：不刷新 DOM —— 原清单与已打开的对照原样保留。
            showConflictBanner(out.data.conflict, out.data.attempted);
            return;
          }
          window.alert((out.data && out.data.error) || "标记提交失败，请稍后重试。");
        })
        .catch(function () {
          window.alert("网络错误，标记未提交。");
        });
      return;
    }

    var asyncForm = event.target.closest ? event.target.closest("form[data-async-detail]") : null;
    if (asyncForm) {
      event.preventDefault();
      fetch(asyncForm.action, {
        method: "POST",
        body: new FormData(asyncForm),
        headers: { "Accept": "text/html" },
        credentials: "same-origin"
      })
        .then(function (resp) { return resp.text(); })
        .then(function (htmlText) {
          swapDetailHtml(htmlText);
          if (activeCompare) return fetchCompare(activeCompare);
          return null;
        })
        .catch(function () { window.location.reload(); });
    }
  });
})();
