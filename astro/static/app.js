/* 亮斑甄别台前端交互：
 * 1) 新建页：动态照片/亮斑行、16 个上限计数、示例数据填充、字段名重排；
 * 2) 结果页：标记表单走 fetch + JSON，成功后刷新；409 冲突时就地显示退回横幅，
 *    不刷新页面（服务器也提供无 JS 的整页 409 回退）。
 */
(function () {
  "use strict";

  var MAX_SPOTS = 16;

  /* ---------------- 新建分析表单 ---------------- */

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
    counter.style.color = n > MAX_SPOTS ? "#c92a2a" : "";
  }

  function addSpotRow(card, x, y) {
    var row = spotRowHtml();
    if (x !== undefined) row.querySelector(".spot-x").value = x;
    if (y !== undefined) row.querySelector(".spot-y").value = y;
    card.querySelector(".spot-rows").appendChild(row);
    renumber();
  }

  if (form && container) {
    // 初始服务端渲染的行也补上统一 name（模板里已写好，这里再归一一次）。
    renumber();

    container.addEventListener("click", function (event) {
      var btn = event.target.closest("[data-action]");
      if (!btn || !container.contains(btn)) return;
      var action = btn.getAttribute("data-action");
      var card = btn.closest("[data-photo-card]");

      if (action === "add-spot" && card) {
        if (filledSpotCount() >= MAX_SPOTS) {
          window.alert("每份分析至多录入 " + MAX_SPOTS + " 个亮斑（已填坐标的行）。");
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

    form.addEventListener("submit", function () {
      renumber();
      var n = filledSpotCount();
      if (n === 0) {
        window.alert("请至少填写 1 个亮斑的 x、y 整数坐标。");
      } else if (n > MAX_SPOTS) {
        window.alert("亮斑总数 " + n + " 超过上限 " + MAX_SPOTS + "，请删减后提交。");
      }
    });
  }

  /* ---------------- 标记表单（fetch + 冲突就地退回） ---------------- */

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
      '<h2>⚠ 标记已退回，原清单保留</h2>' +
      '<p></p><p class="muted"></p>';
    box.querySelector("p").textContent = conflict && conflict.message
      ? conflict.message : "该标记会使某个亮斑失去全部解释。";
    box.querySelector("p.muted").textContent =
      attemptText + " 页面仍展示退回前的清单，可调整标记后重试。";
    slot.innerHTML = "";
    slot.appendChild(box);
    box.scrollIntoView({ behavior: "smooth", block: "start" });
  }

  document.addEventListener("submit", function (event) {
    var markForm = event.target.closest ? event.target.closest(".mark-form") : null;
    if (!markForm) return;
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
          window.location.reload();
          return;
        }
        if (out.status === 409 && out.data && out.data.conflict) {
          showConflictBanner(out.data.conflict, out.data.attempted);
          return;
        }
        window.alert((out.data && out.data.error) || "标记提交失败，请稍后重试。");
      })
      .catch(function () {
        window.alert("网络错误，标记未提交。");
      });
  });
})();
