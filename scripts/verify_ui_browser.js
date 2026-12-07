/* 真实浏览器（Puppeteer + Chromium）端到端 UI 实测。
 * 覆盖：点开待查点对照 -> 两套完整解释渲染；标记被比较点后对照收起+新判定；
 * 标记其他组后已开对照随清单更新；冲突 409 时横幅出现且清单/对照 DOM 保留；
 * 48 亮斑大分析汇总与长对照；新建页 17 同组亮斑前端拦截。
 *
 * 用法（在已启动服务的前提下）：
 *   PUPPETEER_MODULE=/path/to/node_modules/puppeteer \
 *   CHROME_BIN=/path/to/chrome \
 *   SHOT_DIR=/tmp/ui-shots \
 *   BASE_URL=http://127.0.0.1:8000 \
 *   node scripts/verify_ui_browser.js
 * 本机沙箱内的实测命令与结果见 README 第 7 节。
 */
const puppeteer = require(process.env.PUPPETEER_MODULE || "puppeteer");

const BASE = process.env.BASE_URL || process.argv[2] || "http://127.0.0.1:8000";
const CHROME = process.env.CHROME_BIN || "/usr/bin/chromium";
const SHOTS = process.env.SHOT_DIR || "/tmp/astro-ui-shots";
const fs = require("fs");
fs.mkdirSync(SHOTS, { recursive: true });
const results = [];
function check(name, cond, detail) {
  results.push({ name, ok: !!cond, detail: detail || "" });
  console.log(`[${cond ? "PASS" : "FAIL"}] ${name}${detail ? " — " + detail : ""}`);
}

async function api(method, path, payload) {
  const res = await fetch(BASE + path, {
    method,
    headers: payload ? { "Content-Type": "application/json" } : {},
    body: payload ? JSON.stringify(payload) : undefined,
  });
  const text = await res.text();
  let body; try { body = JSON.parse(text); } catch { body = text; }
  return { status: res.status, body };
}

const RICH = {
  title: "UI实测：丰富样例",
  photos: [
    { name: "首张", dx: 0, dy: 0, spots: [{ x: 120, y: 80 }, { x: 300, y: 200 }] },
    { name: "重拍02", dx: 10, dy: -5, spots: [{ x: 120, y: 80 }, { x: 310, y: 195 }, { x: 500, y: 500 }] },
    { name: "重拍03", dx: -4, dy: 2, spots: [{ x: 120, y: 80 }, { x: 296, y: 202 }] },
  ],
};
const TWO_GROUPS = {
  title: "UI实测：两个独立歧义组",
  photos: [{ name: "首张", dx: 0, dy: 0, spots: [{ x: 1, y: 1 }, { x: 2, y: 2 }] }],
};
const DISJOINT48 = {
  title: "UI实测：48 互斥",
  photos: [{ name: "首张", dx: 0, dy: 0, spots: Array.from({ length: 48 }, (_, i) => ({ x: i, y: 7000 + i })) }],
};

async function sleep(ms) { return new Promise((r) => setTimeout(r, ms)); }

(async () => {
  const browser = await puppeteer.launch({
    executablePath: CHROME,
    headless: false, // 由 args 中的 --headless=old 进入旧无头（部分受限容器中新无头会崩溃）
    args: [
      process.env.HEADLESS_MODE === "new" ? "--headless=new" : "--headless=old",
      "--no-sandbox", "--no-zygote", "--single-process",
      "--disable-gpu", "--disable-dev-shm-usage", "--disable-crash-reporter",
      `--user-data-dir=${process.env.CHROME_PROFILE || "/tmp/chrome-pup-profile"}`,
      "--window-size=1440,1100",
    ],
    env: {
      ...process.env,
      HOME: process.env.HOME || "/tmp",
      TMPDIR: process.env.TMPDIR || "/tmp",
      ...(process.env.CHROME_LD_LIBRARY_PATH
        ? { LD_LIBRARY_PATH: process.env.CHROME_LD_LIBRARY_PATH }
        : {}),
      ...(process.env.FONTCONFIG_FILE ? { FONTCONFIG_FILE: process.env.FONTCONFIG_FILE } : {}),
      XDG_CACHE_HOME: process.env.XDG_CACHE_HOME || "/tmp/xdg-cache",
    },
    defaultViewport: { width: 1440, height: 1100 },
  });
  const page = await browser.newPage();
  let dialogMessage = null;
  page.on("dialog", async (d) => { dialogMessage = d.message(); await d.accept(); });
  page.on("console", (m) => { if (m.type() === "error") console.log("  [browser-console-error]", m.text().slice(0, 200)); });
  page.on("pageerror", (e) => console.log("  [pageerror]", String(e).slice(0, 200)));

  try {
    // ============ 场景 1：丰富样例 —— 打开对照 → 必用该点 → 收起+新判定 ============
    console.log("\n--- 场景1：D@(500,500) 对照 → 暗场必用 → 收起并显示新判定 ---");
    const a1 = await api("POST", "/api/analyses", RICH);
    check("创建丰富样例", a1.status === 201, `status=${a1.status}`);
    const aid1 = a1.body.id;
    await page.goto(`${BASE}/analyses/${aid1}`, { waitUntil: "networkidle0" });

    const cmpBtn = await page.waitForSelector(
      'a[data-compare-key][data-cmp-kind="D"][data-cmp-x="500"][data-cmp-y="500"]',
      { timeout: 10000 }
    );
    check("待查卡片上出现对照按钮", !!cmpBtn);
    await cmpBtn.click();
    await page.waitForSelector("#compare-panel", { timeout: 10000 });
    await page.waitForFunction(() => document.querySelectorAll("#compare-panel .compare-col .cover-chip").length >= 6,
      { timeout: 10000 });
    const panelText1 = await page.$eval("#compare-panel", (el) => el.innerText);
    check("对照面板含方案 A/B 与选定点",
      panelText1.includes("方案 A") && panelText1.includes("方案 B") &&
      panelText1.includes("坏点@(500,500)") && panelText1.includes("星点@(490,505)"),
      panelText1.split("\n").slice(0, 12).join(" | ").slice(0, 220));
    check("面板声明组外来源一致", panelText1.includes("组外保持一致的来源") && panelText1.includes("坏点@(120,80)") && panelText1.includes("星点@(300,200)"));
    const chipsA = await page.$$eval("#compare-panel .compare-use .cover-chip", (els) => els.map((e) => e.textContent.trim()));
    const chipsB = await page.$$eval("#compare-panel .compare-skip .cover-chip", (els) => els.map((e) => e.textContent.trim()));
    check("A 列 3 来源含 D500、B 列 3 来源含 S(490,505)",
      chipsA.length === 3 && chipsA.some((t) => t.includes("500,500") && t.includes("坏点")) &&
      chipsB.length === 3 && chipsB.some((t) => t.includes("490,505") && t.includes("星点")),
      `A=${JSON.stringify(chipsA)} B=${JSON.stringify(chipsB)}`);
    await page.$eval("#compare-panel", (el) => el.scrollIntoView());
    await sleep(400);
    await page.screenshot({ path: `${SHOTS}/01_compare_open.png` });
    await (await page.$("#compare-panel")).screenshot({ path: `${SHOTS}/01_compare_panel.png` });

    // 在 D500 卡片上点「定为必用 · 重算」（证据默认暗场照）
    await page.locator('article[data-source-key="D:500:500"] button[name="decision"][value="required"]').click();
    await page.waitForSelector(".compare-collapsed", { timeout: 15000 });
    const notice = await page.$eval(".compare-collapsed", (el) => el.innerText);
    check("标记生效后对照自动收起并给出新判定",
      notice.includes("对照已收起") && notice.includes("坏点@(500,500)") && notice.includes("建议遮蔽"),
      notice.slice(0, 160));
    await page.waitForFunction(() => document.body.innerText.includes("已凭「暗场照」定为"), { timeout: 10000 });
    const pageText1 = await page.evaluate(() => document.getElementById("detail-view").innerText);
    check("清单已更新：D500 带暗场必用徽标且待查区为空",
      pageText1.includes("已凭「暗场照」定为") && pageText1.includes("D@(500, 500)"),
      "");
    const pendingSection = await page.$$eval("section.result-section", (secs) => {
      const h = secs.find((s) => s.querySelector("h2") && s.querySelector("h2").textContent.includes("🟨 待查"));
      return h ? h.innerText.slice(0, 200) : "";
    });
    check("待查分区显示为空提示", pendingSection.includes("没有部分入选的坏点"), pendingSection.replace(/\n/g, " ").slice(0, 120));
    await sleep(300);
    await page.screenshot({ path: `${SHOTS}/02_after_required_collapsed.png`, fullPage: false });

    // ============ 场景 2：标记另一组 → 已开对照随清单更新；冲突 → 保留对照 ============
    console.log("\n--- 场景2：双组样例 —— 他组标记更新对照；冲突退回保留对照 ---");
    const a2 = await api("POST", "/api/analyses", TWO_GROUPS);
    const aid2 = a2.body.id;
    await page.goto(`${BASE}/analyses/${aid2}`, { waitUntil: "networkidle0" });
    await page.waitForSelector('a[data-compare-key][data-cmp-kind="D"][data-cmp-x="1"][data-cmp-y="1"]', { timeout: 10000 });
    await page.click('a[data-compare-key][data-cmp-kind="D"][data-cmp-x="1"][data-cmp-y="1"]');
    await page.waitForSelector("#compare-panel", { timeout: 10000 });
    await page.waitForFunction(() => document.querySelectorAll("#compare-panel .compare-col .cover-chip").length >= 4, { timeout: 10000 });
    const outsideBefore = await page.$eval("#compare-panel .compare-shared", (el) => el.innerText);
    check("初始对照组外一致来源含另一组的 D@(2,2)",
      outsideBefore.includes("坏点@(2,2)"), outsideBefore.replace(/\n/g, " ").slice(0, 160));
    await page.screenshot({ path: `${SHOTS}/03a_two_group_compare.png` });

    // 在 D@(2,2) 卡片上点「排除 · 重算」（成功；D2 被排除 => B 组唯一解释 S2）
    await page.locator('article[data-source-key="D:2:2"] button[name="decision"][value="excluded"]').click();
    // JS 会重绘详情并重新拉取 D1 对照；等待面板内容更新（组外变为星点 S@(2,2)）
    await page.waitForFunction(() => {
      const sh = document.querySelector("#compare-panel .compare-shared");
      return sh && sh.innerText.includes("星点@(2,2)") && !sh.innerText.includes("坏点@(2,2)");
    }, { timeout: 15000 });
    const outsideAfter = await page.$eval("#compare-panel .compare-shared", (el) => el.innerText);
    check("他组标记生效后，已开对照随清单更新（组外改为 S@(2,2)）",
      outsideAfter.includes("星点@(2,2)") && !outsideAfter.includes("坏点@(2,2)"),
      outsideAfter.replace(/\n/g, " ").slice(0, 160));
    const meta2 = await page.$eval("#compare-panel .compare-meta", (el) => el.innerText);
    check("对照计数随标记更新（全局 2 套、D1 仍 1/2 待查）",
      meta2.includes("全局最简解释 2 套") && meta2.includes("1/2"), meta2);
    await page.$eval("#compare-panel", (el) => el.scrollIntoView());
    await sleep(300);
    await page.screenshot({ path: `${SHOTS}/03b_compare_updated.png` });

    // 现在对 S@(2,2) 点「排除 · 重算」=> 双端排除冲突 409
    await page.waitForSelector('article[data-source-key="S:2:2"] button[name="decision"][value="excluded"]', { timeout: 10000 });
    await page.locator('article[data-source-key="S:2:2"] button[name="decision"][value="excluded"]').click();
    await page.waitForSelector("#conflict-banner-slot .js-conflict", { timeout: 15000 });
    const banner = await page.$eval("#conflict-banner-slot .js-conflict", (el) => el.innerText);
    check("冲突时就地显示退回横幅", banner.includes("标记已退回，原清单与对照保留") && banner.includes("失去全部解释"),
      banner.replace(/\n/g, " ").slice(0, 200));
    // 关键：409 不刷新 DOM —— 对照面板仍在且仍是更新后的那套
    const panelStill = await page.$("#compare-panel");
    const panelText2 = panelStill ? await page.$eval("#compare-panel", (el) => el.innerText) : "";
    check("冲突退回后已打开的对照原样保留（面板仍在、内容为更新后口径）",
      !!panelStill && panelText2.includes("坏点@(1,1)") && panelText2.includes("星点@(2,2)")
      && !await page.$(".compare-collapsed"), "");
    const api2 = await api("GET", `/api/analyses/${aid2}`);
    check("被退回的 S 排除未入库（仍只有 D2 排除一条）",
      api2.status === 200 && api2.body.markings.length === 1 &&
      api2.body.markings[0].source_kind === "D" && api2.body.markings[0].decision === "excluded",
      JSON.stringify(api2.body.markings.map((m) => [m.source_kind, m.decision])));
    await sleep(300);
    await page.$eval("#conflict-banner-slot", (el) => el.scrollIntoView({ block: "start" }));
    await sleep(300);
    await page.screenshot({ path: `${SHOTS}/04_conflict_banner.png` });
    await page.$eval("#compare-panel", (el) => el.scrollIntoView());
    await sleep(200);
    await page.screenshot({ path: `${SHOTS}/04_conflict_preserves.png` });

    // ============ 场景 3：48 亮斑大分析 UI 汇总 + 长对照 ============
    console.log("\n--- 场景3：48 互斥亮斑详情页汇总与对照 ---");
    const a3 = await api("POST", "/api/analyses", DISJOINT48);
    const aid3 = a3.body.id;
    await page.goto(`${BASE}/analyses/${aid3}`, { waitUntil: "networkidle0" });
    const statText = await page.$eval(".stat-grid", (el) => el.innerText);
    check("大分析统计卡显示 2^48 精确总数（千分位）", statText.includes("281,474,976,710,656"), statText.replace(/\n/g, " "));
    const groupSection = await page.$eval(".group-list", (el) => el.innerText);
    check("分组清单渲染 48 个组块", (await page.$$(".group-block")).length === 48);
    check("分组清单文本含第 48 组", groupSection.includes("第 48 组"));
    await page.screenshot({ path: `${SHOTS}/05_large_summary.png` });
    await page.click('a[data-compare-key][data-cmp-kind="D"][data-cmp-x="0"][data-cmp-y="7000"]');
    await page.waitForSelector("#compare-panel", { timeout: 10000 });
    await page.waitForFunction(() => document.querySelectorAll("#compare-panel .compare-use .cover-chip").length === 48,
      { timeout: 15000 });
    const useChips = await page.$$eval("#compare-panel .compare-use .cover-chip", (els) => els.length);
    const skipChips = await page.$$eval("#compare-panel .compare-skip .cover-chip", (els) => els.length);
    const sharedChips = await page.$$eval("#compare-panel .compare-shared .cover-chip", (els) => els.length);
    check("48 组合对照：A/B 各 48 个来源芯片、组外一致 47",
      useChips === 48 && skipChips === 48 && sharedChips === 47,
      `use=${useChips} skip=${skipChips} shared=${sharedChips}`);
    await (await page.$("#compare-panel")).screenshot({ path: `${SHOTS}/06_large_compare.png` });

    // ============ 场景 4：新建表单前端分组上限预检（17 个同坐标亮斑） ============
    console.log("\n--- 场景4：新建页 17 同组亮斑的前端拦截 ---");
    dialogMessage = null;
    await page.goto(`${BASE}/new`, { waitUntil: "networkidle0" });
    // 首张照片初始 2 行；再点 15 次「＋ 添加亮斑」凑足 17 行
    for (let i = 0; i < 15; i++) {
      await page.click('[data-photo-card]:nth-child(1) [data-action="add-spot"], .photo-card:first-child [data-action="add-spot"]');
      await sleep(30);
    }
    const rowCount = await page.$$eval('.photo-card:first-child .spot-row', (els) => els.length);
    check("首张照片可动态加到 17 行", rowCount === 17, `rows=${rowCount}`);
    // 全部填成同一坐标 (300,200) => 17 个亮斑同属一个组（派发 input 以触发实时计数）
    await page.$$eval('.photo-card:first-child .spot-row', (rows) => {
      rows.forEach((r) => {
        const x = r.querySelector(".spot-x");
        const y = r.querySelector(".spot-y");
        x.value = "300"; y.value = "200";
        x.dispatchEvent(new Event("input", { bubbles: true }));
        y.dispatchEvent(new Event("input", { bubbles: true }));
      });
    });
    const counterText = await page.$eval("#spot-counter", (el) => el.innerText);
    check("计数器显示已填 17", counterText.includes("17"), counterText);
    await page.screenshot({ path: `${SHOTS}/07_new_group17.png` });
    await page.click('#analysis-form button[type="submit"]');
    await sleep(1000);
    check("提交被前端拦截并弹出分组拆分提示（含第 1 组/17/16）",
      !!dialogMessage && dialogMessage.includes("第 1 组") && dialogMessage.includes("17") && dialogMessage.includes("16"),
      dialogMessage || "(无弹窗)");
    check("拦截后仍停留在 /new（未跳转、未入库）", page.url().includes("/new"), page.url());

    console.log("\n=== 浏览器 UI 实测汇总 ===");
    const passed = results.filter((r) => r.ok).length;
    for (const r of results) if (!r.ok) console.log("  未通过:", r.name, r.detail);
    console.log(`${passed}/${results.length} 项断言通过`);
    await browser.close();
    process.exit(passed === results.length ? 0 : 1);
  } catch (e) {
    console.error("UI 测试异常:", e);
    try { await page.screenshot({ path: `${SHOTS}/99_error.png` }); } catch {}
    await browser.close();
    process.exit(2);
  }
})();
