import { test, expect, type Page } from "@playwright/test";
import { randomUUID } from "node:crypto";

const button = (page: Page, name: string) =>
  page.getByRole("button", { name, exact: true });
const tab = (page: Page, name: string) =>
  page.locator(".tabs").getByRole("button", { name: new RegExp("^" + name) });
const prose = (page: Page) => page.getByRole("textbox", { name: "小说正文" });
async function register(page: Page) {
  await page.goto("/");
  await button(page, "注册新账号").click();
  await page.getByLabel("账号").fill("lib_" + randomUUID());
  await page.getByLabel("密码").fill(randomUUID());
  await button(page, "注册并进入书架").click();
}
async function importText(page: Page, lines: string[]) {
  await register(page);
  await button(page, "导入旧稿").click();
  await page.getByLabel("书名").fill("秋笺");
  await button(page, "选择稿件").click();
  await page.getByLabel("原稿 TXT").setInputFiles({
    name: "letters.txt",
    mimeType: "text/plain",
    buffer: Buffer.from(
      lines
        .map((text, n) => "第" + (n + 1) + "章 旧信\\n" + text + "\\n")
        .join("\\n")
        .replaceAll("\\n", "\n"),
    ),
  });
  await button(page, "导入并分章").click();
  await expect(prose(page)).toBeVisible();
  await expect(page.locator(".indexHint")).toContainText(
    "已整理 " + lines.length + " / " + lines.length + " 章",
    { timeout: 18000 },
  );
}
test("写作只轮询状态，全书面板按版分页，取消后重开可跨章定位", async ({
  page,
}) => {
  test.setTimeout(55000);
  const queries: string[] = [];
  const states: string[] = [];
  page.on("response", async (response) => {
    const url = new URL(response.url());
    if (url.pathname.endsWith("/memory")) queries.push(url.search);
    if (url.pathname.endsWith("/memory/status") && response.ok())
      states.push((await response.json()).etag);
  });
  const body = Array.from({ length: 49 }, (_, i) =>
    i === 0
      ? "田青公开保护朱白。"
      : i === 48
        ? "田青私下提防朱白。"
        : "岸边无人。",
  );
  await importText(page, body);
  await expect
    .poll(() => states.length > 1 && states.at(-2) === states.at(-1), {
      timeout: 20000,
    })
    .toBe(true);
  const count = queries.length;
  const before = states.length;
  await expect
    .poll(() => states.length, { timeout: 9000 })
    .toBeGreaterThan(before);
  expect(queries.length).toBe(count);
  expect(queries.every((q) => q.includes("chapter_id="))).toBe(true);
  let unblock: () => void = () => {};
  const paused = new Promise<void>((resolve) => {
    unblock = resolve;
  });
  await page.route(
    "**/memory?section=all&page=2&*",
    async (route) => {
      await paused;
      await route.continue();
    },
    { times: 1 },
  );
  await page.keyboard.press("Meta+k");
  await expect(page.locator(".library .indexHint")).toContainText("24 / 49");
  await button(page, "停止读取").click();
  await expect(button(page, "重新读取")).toBeVisible();
  unblock();
  await button(page, "重新读取").click();
  await tab(page, "人物").click();
  await expect(page.locator(".library .indexHint")).toHaveCount(0);
  const pages = queries
    .filter((q) => q.includes("section=all"))
    .map((q) => new URLSearchParams(q));
  expect(pages.slice(-3).map((p) => p.get("page"))).toEqual(["1", "2", "3"]);
  expect(pages.every((p) => p.has("revision") && p.has("memory_version"))).toBe(
    true,
  );
  await expect(
    page.locator(".results button.entry").filter({ hasText: "田青" }),
  ).toHaveCount(1);
  await page
    .locator(".results button.entry")
    .filter({ hasText: "田青" })
    .click();
  await page.locator(".quote").filter({ hasText: "第1章" }).first().click();
  await expect(page.locator(".source mark")).toBeVisible();
  await button(page, "回到第49章落笔处").click();
  await expect(prose(page)).toBeFocused();
  await expect(prose(page)).toContainText("提防");
});
test("新书不建章即可保存构思、按大纲审读并回查授权状态", async ({
  page,
}, info) => {
  await register(page);
  await button(page, "新书").click();
  await page.getByLabel("书名").fill("三更之前");
  await button(page, "先写构思或大纲").click();
  await page.getByLabel("创作目标").fill("保持悬念。");
  await page
    .getByLabel("构思或大纲与出场条件", { exact: true })
    .fill("在夜船离开之前交还灯笼。");
  await expect(button(page, "保存目标与大纲")).toBeInViewport();
  const attach = page.waitForEvent("filechooser");
  await button(page, "构思或大纲与出场条件 · 从 TXT 读取").press("Enter");
  await (
    await attach
  ).setFiles({
    name: "思路.txt",
    mimeType: "text/plain",
    buffer: Buffer.from("补充目标"),
  });
  await expect(page.getByText("思路.txt")).toBeVisible();
  await expect(
    page.getByLabel("构思或大纲与出场条件", { exact: true }),
  ).toHaveValue(/补充目标/);
  await button(page, "保存目标与大纲").click();
  await button(page, "审阅大纲").click();
  await expect(page.getByLabel("审读对象")).toHaveValue("outline");
  await button(page, "发起审稿").click();
  await expect(page.locator(".reviewPanel")).toContainText("尚未获准");
  await page.screenshot({ path: info.outputPath("prewriting.png") });
  await button(page, "关闭审稿").click();
  await button(page, "审稿记录").click();
  await expect(page.locator(".reviewPanel")).toContainText("尚未获准");
  await button(page, "关闭审稿").click();
  await button(page, "返回作品").click();
  await expect(button(page, "新章")).toBeVisible();
  await expect(prose(page)).toHaveCount(0);
});
test("从空稿增加人物、关系、个人目标和故事线事件", async ({ page }, info) => {
  await register(page);
  await button(page, "新书").click();
  await page.getByLabel("书名").fill("旧画");
  await button(page, "开始写作").click();
  await expect(prose(page)).toBeVisible();
  await expect(page.locator(".indexHint")).toContainText("已整理 1 / 1", {
    timeout: 14000,
  });
  await page.keyboard.press("Meta+k");
  await tab(page, "人物").click();
  const dialog = page.locator("dialog");
  async function save() {
    const write = page.waitForResponse((r) =>
      r.url().endsWith("/memory/correct"),
    );
    await dialog.getByRole("button", { name: "保存" }).click();
    expect((await write).status()).toBe(200);
    await expect(dialog).toHaveCount(0);
  }
  for (const name of ["霜禾", "徐杳"]) {
    await button(page, "新增人物").click();
    await dialog.getByLabel("姓名").fill(name);
    await save();
    await expect(
      page.locator("button.entry").filter({ hasText: name }),
    ).toHaveCount(1);
  }
  await button(page, "新增关系").click();
  await dialog.getByLabel("关系", { exact: true }).fill("交还旧画");
  await save();
  await expect(page.locator(".results")).toContainText("交还旧画");
  await tab(page, "大纲与目标").click();
  await page.getByLabel("对照范围").selectOption({ index: 1 });
  await page.getByText("补充记录").click();
  await page.locator(".planCompare").getByLabel("名称").fill("人物的目标");
  await page.locator(".planCompare").getByLabel("说明").fill("找回原画");
  await page
    .locator(".planCompare")
    .getByRole("button", { name: "保存", exact: true })
    .click();
  await expect(page.locator(".planCompare article")).toContainText("找回原画");
  await tab(page, "故事线").click();
  await button(page, "新增故事线").click();
  await dialog.getByLabel("故事线名称").fill("画上的鸟");
  await dialog.getByLabel("目标").fill("证实失窃画作");
  await save();
  await button(page, "新增事件").click();
  await dialog.getByLabel("事件名称").fill("线索");
  await dialog.getByLabel("事件性质").selectOption("advance");
  await dialog.getByLabel("说明").fill("画上的鸟少了一只");
  await save();
  await expect(page.locator(".threadBook")).toContainText("画上的鸟少了一只");
  await page.screenshot({ path: info.outputPath("created.png") });
});

test("查证输入防抖、段内截止、问答未授权与原文回跳", async ({ page }, info) => {
  await importText(page, [
    "浮桥刚修好。",
    "她在𠀀字旁画圈。离开之前又拿走贝壳。",
  ]);
  await page.keyboard.press("Meta+f");
  await page.getByLabel("查找本章").fill("画圈");
  await page.getByLabel("查找本章").press("Enter");
  await button(page, "查这段").click();
  const input = page.getByRole("textbox", { name: "查全书" });
  const requests: { q: string; offset?: number }[] = [];
  page.on("request", (request) => {
    if (request.url().endsWith("/memory/search")) {
      expect(request.method()).toEqual("POST");
      requests.push(request.postDataJSON());
    }
  });
  await page.getByLabel("只检索至选段末尾").check();
  await input.fill("贝");
  await input.fill("贝壳");
  await expect(page.getByText(/共 0 条/)).toBeVisible({ timeout: 8000 });
  expect(requests.length).toBe(1);
  expect(requests[0].offset).toEqual(Array.from("她在𠀀字旁画圈").length);
  await tab(page, "问这本书").click();
  await page.getByLabel("改为截至本章选段末尾").check();
  const ask = page.waitForRequest((r) => r.url().endsWith("/memory/ask"));
  await button(page, "查证").click();
  expect((await ask).postDataJSON().offset).toEqual(
    Array.from("她在𠀀字旁画圈").length,
  );
  await expect(page.getByText(/本次问答尚未授权/)).toBeVisible();
  await tab(page, "综合").click();
  await input.fill("浮桥");
  await page
    .locator(".results .quote")
    .filter({ hasText: "第1章" })
    .first()
    .click();
  await expect(page.locator(".source mark")).toContainText("浮桥");
  await button(page, "回到第2章落笔处").click();
  await expect
    .poll(() => page.evaluate(() => window.getSelection()?.toString()))
    .toBe("画圈");
  await button(page, "审选段").click();
  await expect(page.getByLabel("审读对象")).toHaveValue("selection");
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(page.locator(".reviewPanel")).toBeInViewport();
  await page.screenshot({ path: info.outputPath("review-narrow.png") });
});
test("手标伏笔、留白、延后、恢复、部分及全部兑现", async ({ page }, info) => {
  await importText(page, ["屋里的旧门半开。"]);
  await page.keyboard.press("Meta+f");
  await page.getByLabel("查找本章").fill("旧门");
  await page.getByLabel("查找本章").press("Enter");
  await button(page, "标伏笔").click();
  await page.getByRole("dialog").getByLabel("名称").fill("门后的秘密");
  await button(page, "保存").click();
  const hook = page.locator(".hookItem").filter({ hasText: "门后的秘密" });
  await expect(hook).toHaveCount(1);
  await hook.locator("summary").click();
  await hook.getByRole("button", { name: "留白", exact: true }).click();
  await expect(hook.locator("summary")).toContainText("留白");
  async function open() {
    if (!(await hook.evaluate((el) => (el as HTMLDetailsElement).open)))
      await hook.locator("summary").click();
  }
  await open();
  await hook.getByLabel("处理伏笔").selectOption("defer");
  await hook.getByLabel("提醒日").fill("2035-06-01");
  await hook.getByRole("button", { name: "保存" }).click();
  await expect(hook.locator("summary")).toContainText("延后");
  await open();
  await hook.getByRole("button", { name: "恢复提醒" }).click();
  await expect(hook.locator("summary")).not.toContainText("延后");
  await expect(hook.locator("summary")).toContainText("待回收");
  await expect(hook.locator("summary")).not.toContainText("延后");
  for (const [action, label] of [
    ["partial", "部分兑现"],
    ["paid", "已回收"],
  ]) {
    await open();
    await hook.getByLabel("处理伏笔").selectOption(action);
    await hook.getByRole("button", { name: "保存" }).click();
    await expect(hook.locator("summary")).toContainText(label);
  }
  await page.screenshot({ path: info.outputPath("hooks.png") });
});
test("同版校正遇到外部更新，保留输入且不自动覆写", async ({ page }) => {
  await importText(page, ["小船经过了石桥。"]);
  await page.keyboard.press("Meta+k");
  await tab(page, "人物").click();
  await button(page, "新增人物").click();
  const dialog = page.locator("dialog");
  await dialog.getByLabel("姓名").fill("本机输入");
  const writes: number[] = [];
  page.on("response", (r) => {
    if (r.url().endsWith("/memory/correct")) writes.push(r.status());
  });
  await page.route(
    "**/memory/correct",
    async (route) => {
      const body = route.request().postDataJSON();
      const rival = await page.request.post(route.request().url(), {
        headers: { "X-Snow-Novel": "1" },
        data: { ...body, name: "另一端补充", operation_id: randomUUID() },
      });
      expect(rival.status()).toBe(200);
      await route.continue();
    },
    { times: 1 },
  );
  await dialog.getByRole("button", { name: "保存" }).click();
  await expect(page.getByLabel("本次未保存的输入")).toHaveValue(/本机输入/);
  await button(page, "重新读取资料").click();
  await expect(page.locator(".results")).toContainText("另一端补充");
  await expect(page.locator(".results")).not.toContainText("本机输入");
  await button(page, "查看未保存输入").click();
  await expect(page.getByLabel("本次未保存的输入")).toHaveValue(/本机输入/);
  expect(writes).toEqual([409]);
});

test("全书换版期间已等完的查名不再等第二次防抖", async ({ page }) => {
  await page.clock.install();
  await importText(page, ["岸边的阮衡轻叩船舷。"]);
  await page.clock.pauseAt((await page.evaluate(() => Date.now())) + 1000);
  const input = page.getByRole("textbox", { name: "查全书" });
  const searches: unknown[] = [];
  page.on("request", (r) => {
    if (r.url().endsWith("/memory/search")) searches.push(r.postDataJSON());
  });
  await page.route(
    "**/memory?section=all&page=1&*",
    async (route) => {
      const url = new URL(route.request().url());
      const result = await page.request.post(url.pathname + "/correct", {
        headers: { "X-Snow-Novel": "1" },
        data: {
          kind: "person",
          action: "create",
          name: "舟客",
          operation_id: randomUUID(),
          base_version: Number(url.searchParams.get("memory_version")),
          revision: Number(url.searchParams.get("revision")),
        },
      });
      expect(result.status()).toBe(200);
      await input.fill("阮衡");
      await route.continue();
    },
    { times: 1 },
  );
  await page.keyboard.press("Meta+k");
  const panel = page.locator(".library");
  await expect(panel).toContainText("资料版次有变化");
  await page.clock.runFor(499);
  expect(searches).toEqual([]);
  await page.clock.runFor(1);
  await expect
    .poll(async () => {
      await page.clock.runFor(10);
      return panel.locator("article.entry .quote span").allTextContents();
    })
    .toEqual(["阮衡"]);
  await expect(input).toBeFocused();
  await page.clock.runFor(500);
  expect(searches).toEqual([{ q: "阮衡", page: 1 }]);
});

test("连续换版不反复下载全书，重试后仅显示新资料", async ({ page }) => {
  await importText(page, ["黑夜里的渡口。"]);
  let races = 0;
  const input = page.getByRole("textbox", { name: "查全书" });
  const searches: string[] = [];
  page.on("request", (r) => {
    if (r.url().endsWith("/memory/search")) searches.push(r.postDataJSON().q);
  });
  await page.route("**/memory?section=all&page=1&*", async (route) => {
    const url = new URL(route.request().url());
    races++;
    if (races === 1) await input.fill("渡口");
    if (races <= 3) {
      const result = await page.request.post(url.pathname + "/correct", {
        headers: { "X-Snow-Novel": "1" },
        data: {
          kind: "person",
          action: "create",
          name: "舟客" + races,
          operation_id: randomUUID(),
          base_version: Number(url.searchParams.get("memory_version")),
          revision: Number(url.searchParams.get("revision")),
        },
      });
      expect(result.status()).toBe(200);
    }
    await route.continue();
  });
  await page.keyboard.press("Meta+k");
  await expect(page.locator(".library")).toContainText("连续换版", {
    timeout: 13000,
  });
  expect(races).toBe(3);
  expect(searches).toEqual([]);
  await input.clear();
  await button(page, "重试").click();
  await expect(page.locator(".results")).toContainText("舟客3");
  await expect(
    page.locator(".results button.entry").filter({ hasText: /舟客/ }),
  ).toHaveCount(3);
  expect(races).toBe(4);
  expect(searches).toEqual([]);
});

test("修改正文及撤销不会重新激活旧审阅", async ({ page }) => {
  await importText(page, ["雨落在窗台上。"]);
  await button(page, "审稿").click();
  await button(page, "发起审稿").click();
  const panel = page.locator(".reviewPanel");
  await expect(panel).toContainText("尚未获准");
  await prose(page).click();
  await page.keyboard.insertText("月亮升起。");
  await expect(panel).toContainText("旧报告不再适用");
  await expect(page.getByRole("status")).toHaveText("已存云端 · 版本 2");
  await button(page, "撤销").click();
  await expect(page.getByRole("status")).toHaveText("已存云端 · 版本 3");
  await expect(panel).toContainText("旧报告不再适用");
  await expect(panel.getByText("授权与重试")).toHaveCount(0);
  await button(page, "记录").click();
  await expect(
    panel.getByRole("button", { name: /审稿 · 第1章/ }),
  ).toContainText("未复核");
});
test("揭名之前的人物视角仅用截止点身份，改范围须重新选人", async ({
  page,
}, info) => {
  await importText(page, ["雪客看见青瓷瓶。", "雪客本名林岑。"]);
  await page.keyboard.press("Meta+k");
  await tab(page, "问这本书").click();
  const panel = page.locator(".materials");
  const roles = panel.getByLabel("视角");
  const through = panel.locator("[name=through]");
  await expect(roles).toContainText("林岑");
  await roles.selectOption({ index: 1 });
  const laterId = await roles.inputValue();
  await panel.getByLabel("想查证什么").fill("青瓷瓶");
  await through.selectOption({ index: 0 });
  await expect(roles).toHaveValue("reselect");
  await expect(button(page, "查证")).toBeDisabled();
  await expect(button(page, "只查原文与证据")).toBeDisabled();
  await expect(roles).toContainText("雪客");
  await expect(panel).not.toContainText("林岑");
  await roles.selectOption({ index: 2 });
  const person_id = await roles.inputValue();
  expect(person_id).not.toEqual(laterId);
  const search = page.waitForResponse((r) =>
    r.url().endsWith("/memory/search"),
  );
  await button(page, "只查原文与证据").click();
  const source = await search;
  expect(source.status()).toBe(200);
  expect(source.request().postDataJSON()).toMatchObject({
    person_id,
    through: await through.inputValue(),
  });
  expect(await source.text()).not.toContain("林岑");
  await expect(panel.locator(".quote").first()).toContainText("青瓷瓶");
  await expect(panel).not.toContainText("林岑");
  await page.screenshot({ path: info.outputPath("early-identity.png") });
  const ask = page.waitForRequest((r) => r.url().endsWith("/memory/ask"));
  await button(page, "查证").click();
  expect((await ask).postDataJSON()).toMatchObject({
    person_id,
    through: await through.inputValue(),
    allow_model: false,
  });
  await expect(panel).toContainText("本次问答尚未授权");
  await through.selectOption({ index: 1 });
  await expect(roles).toHaveValue("reselect");
  await expect(panel).not.toContainText("本次问答尚未授权");
});

test("本轮目标与标准可继承、清空或覆盖，且不会改书级资料", async ({ page }) => {
  await importText(page, ["笛声停了。"]);
  await page.keyboard.press("Meta+k");
  await tab(page, "大纲与目标").click();
  await page.getByLabel("创作目标").fill("让人听清停顿");
  await page.getByLabel("自定评价标准").fill("声音\n节奏");
  await button(page, "保存目标与大纲").click();
  await expect(
    page.getByRole("button", { name: /已保存 · 版本/ }),
  ).toBeVisible();
  await button(page, "关闭查书").click();
  await button(page, "审稿").click();
  const panel = page.locator(".reviewPanel");
  const goal = panel.getByLabel("本次创作目标");
  const criteria = panel.getByLabel(/评价标准/);
  const submit = async () => {
    const pending = page.waitForResponse(
      (r) => r.url().endsWith("/reviews") && r.request().method() === "POST",
    );
    await button(page, "发起审稿").click();
    const response = await pending;
    expect(response.status()).toBe(200);
    const review = await response.json();
    await expect(panel).toContainText("尚未获准");
    await panel.getByText(/本次目标与标准/).click();
    await expect(panel).toContainText("书级资料版本");
    await button(page, "范围与标准").click();
    return {
      settings: review.settings,
      sent: response.request().postDataJSON(),
    };
  };
  await expect(goal).toHaveValue("让人听清停顿");
  await expect(criteria).toHaveValue("声音\n节奏");
  await panel.getByLabel("审读方式").selectOption("focused");
  const first = await submit();
  expect(first.sent).not.toHaveProperty("criteria");
  expect(first.sent).not.toHaveProperty("goal");
  expect(first.settings).toMatchObject({
    goal_source: "book",
    criteria_source: "book",
    criteria: ["声音", "节奏"],
  });
  await goal.fill("");
  await criteria.fill("");
  const cleared = await submit();
  expect(cleared.settings).toMatchObject({
    goal_source: "cleared",
    criteria_source: "cleared",
    goal: "",
    criteria: [],
  });
  await goal.fill("保持等候感");
  await criteria.fill("环境音");
  const changed = await submit();
  expect(changed.settings).toMatchObject({
    goal_source: "override",
    criteria_source: "override",
    goal: "保持等候感",
    criteria: ["环境音"],
  });
  await expect(goal).toHaveValue("让人听清停顿");
  await expect(criteria).toHaveValue("声音\n节奏");
});
test("复审选段出现同句歧义时停止并重新选择", async ({ page }) => {
  await importText(page, ["玉佩是假的。"]);
  async function select(text: string) {
    await page.keyboard.press("Meta+f");
    await page.getByLabel("查找本章").fill(text);
    await page.getByLabel("查找本章").press("Enter");
    await button(page, "审选段").click();
  }
  await select("玉佩是假的");
  await button(page, "发起审稿").click();
  const panel = page.locator(".reviewPanel");
  await expect(panel).toContainText("尚未获准");
  await prose(page).click();
  await page.keyboard.press("Meta+ArrowRight");
  await page.keyboard.insertText("玉佩是假的。两句重复。");
  await expect(page.getByRole("status")).toHaveText("已存云端 · 版本 2");
  await panel.getByText("按现稿重新审阅", { exact: true }).click();
  // Saving the chapter and publishing its memory are separate operations.
  await expect(panel.locator("details[open] .grant")).toContainText(
    "书稿版 2 · 整理版 2",
    { timeout: 18000 },
  );
  const recheck = page.waitForResponse((r) => r.url().endsWith("/rereview"));
  await button(page, "发起复审").click();
  expect((await recheck).status()).toBe(409);
  await expect(panel).toContainText("不唯一");
  await button(page, "返回正文重新选择").click();
  await select("两句重复");
  await expect(panel.locator("blockquote")).toHaveText("两句重复");
  const pending = page.waitForResponse(
    (r) => r.url().endsWith("/reviews") && r.request().method() === "POST",
  );
  await button(page, "发起审稿").click();
  const res = await pending;
  expect(res.status()).toBe(200);
  expect(res.request().postDataJSON()).toMatchObject({
    scope: "selection",
    version: 2,
    start: { offset: 12 },
    end: { offset: 16 },
    revision: 2,
    memory_version: 2,
  });

  // The same selection sent with the previous memory must still be rejected.
  const stale = await page.request.post(res.url(), {
    headers: { "X-Snow-Novel": "1" },
    data: {
      ...res.request().postDataJSON(),
      operation_id: randomUUID(),
      memory_version: 1,
    },
  });
  expect(stale.status()).toBe(409);
  expect(stale.headers()["x-review-reselect"]).toBe("required");
});
