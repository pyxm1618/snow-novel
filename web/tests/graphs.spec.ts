import { test, expect, type Page } from "@playwright/test";
import { randomUUID } from "node:crypto";
import { memorySchema } from "../src/memory";

const button = (page: Page, name: string) =>
  page.getByRole("button", { name, exact: true });
const groups = [
  ["溪南", "柳明", "林影", "朱仪"],
  ["北港", "陈意", "陈远", "曾齐"],
  ["书院", "周采", "严映", "辛落"],
  ["山居", "江浩", "顾冕", "左平"],
  ["渡口", "何清", "苏穆", "章白"],
  ["商行", "许音", "苗时", "周璃"],
];
const titles = [
  "寻找铜镜",
  "重修石桥",
  "救回山雀",
  "归还旧画",
  "运送药草",
  "重开学堂",
  "重修古宅",
  "修复水车",
  "寻找月桂",
  "重铸铜铃",
  "解开绳结",
  "修理旧船",
];
function manuscript() {
  const actions = ["保护", "提防", "追随", "信任", "怀疑", "疏远"];
  const text = titles.map((title, i) => [
    "第" + (i + 1) + "卷",
    "第" + (i + 1) + "章 风物",
    "林泉立誓" + title + "。",
  ]);
  groups.forEach(([, first, ...others], i) => {
    text[i].push("林泉公开" + actions[i] + first + "。");
    for (const person of others) text[i].push(person + "私下信任林泉。");
  });
  text[0].push("柳明私下信任林泉。", "林泉收到北港来信。");
  text[3].push("林泉又提起寻找铜镜。");
  text[5].push("林泉公开提防柳明。", "林泉暂停重修石桥。");
  text[9].push("林泉又提起寻找铜镜。", "柳明私下提防林泉。");
  text[11].push("林泉公开保护辛落。");
  return text.flat().join("\n");
}
async function importGraphBook(page: Page) {
  let path = "";
  page.on("response", (response) => {
    if (response.url().endsWith("/memory/status"))
      path = new URL(response.url()).pathname.replace(/\/status$/, "");
  });
  await page.goto("/");
  await button(page, "注册新账号").click();
  await page.getByLabel("账号").fill("net_" + randomUUID());
  await page.getByLabel("密码").fill(randomUUID());
  await button(page, "注册并进入书架").click();
  await button(page, "导入旧稿").click();
  await page.getByLabel("书名").fill("泉边十二记");
  await button(page, "选择稿件").click();
  await page.getByLabel("原稿 TXT").setInputFiles({
    name: "river.txt",
    mimeType: "text/plain",
    buffer: Buffer.from(manuscript()),
  });
  await button(page, "导入并分章").click();
  await expect.poll(() => path).not.toEqual("");
  const read = () =>
    page.evaluate(async (url) => {
      const response = await fetch(url, { headers: { "X-Snow-Novel": "1" } });
      return { status: response.status, body: await response.json() };
    }, path);
  const checked = ({ status, body }: { status: number; body: unknown }) => {
    expect(status, "读取关系图的全书快照").toBe(200);
    return memorySchema.parse(body);
  };
  const current = async () => checked(await read());
  await expect
    .poll(
      async () => {
        const result = await read();
        // The queue may publish a newer edition during this initial snapshot.
        if (
          result.status === 409 &&
          result.body?.detail === "查阅期间书稿或证据已更新，请按最新版本重查"
        )
          return undefined;
        return checked(result).progress.done;
      },
      { timeout: 17000 },
    )
    .toBe(12);
  const snapshot = await current();
  expect(snapshot.model_enabled).toBe(false);
  expect(snapshot.people.some((p) => p.name === "林泉")).toBe(true);
  let version = snapshot.memory_version;
  for (const p of snapshot.people) {
    const group = groups.find((g) => g.includes(p.name));
    if (!group) continue;
    const status = await page.evaluate(
      async ({ url, body }) =>
        (
          await fetch(url + "/correct", {
            method: "POST",
            headers: {
              "X-Snow-Novel": "1",
              "Content-Type": "application/json",
            },
            body: JSON.stringify(body),
          })
        ).status,
      {
        url: path,
        body: {
          kind: "person",
          action: "edit",
          id: p.id,
          faction: group[0],
          operation_id: randomUUID(),
          revision: snapshot.revision,
          base_version: version,
        },
      },
    );
    expect(status).toBe(200);
    version++;
  }
  return current;
}
// ResizeObserver delivery errors reach the window even when the browser
// protocol does not forward them as pageerror exceptions.
async function watchWindow(page: Page) {
  await page.evaluate(() => {
    window.addEventListener("error", (event) => {
      document.documentElement.dataset.graphWindowError = event.message;
    });
  });
}
async function checkWindow(page: Page) {
  const error = await page.evaluate(async () => {
    await new Promise((resolve) =>
      requestAnimationFrame(() => requestAnimationFrame(resolve)),
    );
    return document.documentElement.dataset.graphWindowError;
  });
  expect(error).toBeUndefined();
}
test("按章回查人物，保存校正，比较与整理跨卷线索", async ({ page }, info) => {
  test.setTimeout(85000);
  page.setDefaultTimeout(7000);
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  const current = await importGraphBook(page);
  await page.reload();
  await watchWindow(page);
  await page.getByRole("button", { name: /泉边十二记/ }).click();
  await expect(button(page, "关系网 ↗")).toBeVisible();
  await page.keyboard.press("Meta+f");
  await page.getByLabel("查找本章").fill("修理旧船");
  await page.getByLabel("查找本章").press("Enter");
  await expect(page.getByLabel("选段工具")).toBeVisible();
  const y = await page.locator(".paperScroll").evaluate((el) => el.scrollTop);
  await button(page, "查这段").click();
  await page.getByRole("button", { name: /^人物 \d+/ }).click();
  await page.getByRole("textbox", { name: "查全书" }).fill("林泉");
  await button(page, "人物关系网 ↗").click();
  await expect(page.locator(".mapGroup")).toHaveCount(6, { timeout: 10000 });
  await expect(page.locator(".chosenDot")).toContainText("柳明");
  await page.locator(".tiePath text").first().click();
  await page.screenshot({ path: info.outputPath("relations.png") });
  const center = page.locator(".centerDot");
  const width = () => center.evaluate((el) => el.getBoundingClientRect().width);
  const initialWidth = await width();
  await page.getByLabel("放大", { exact: true }).click();
  await expect.poll(width).toBeGreaterThan(initialWidth);
  await page.getByLabel("适合窗口").click();
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(page.locator(".mapGroup")).toHaveCount(2);
  await button(page, "下一组").click();
  await expect(page.locator(".chosenDot")).not.toContainText("柳明");
  await button(page, "上一组").click();
  await expect(page.locator(".mapGroup").first()).toBeInViewport();
  await page.screenshot({ path: info.outputPath("narrow.png") });
  await page.locator(".chosenDot").click();
  await button(page, "人物认知").click();
  await expect(button(page, "补充认知")).toBeVisible();
  await button(page, "关系变化").click();
  await page.setViewportSize({ width: 1440, height: 900 });
  await button(page, "只看变化").click();
  await page.getByLabel("起始章").selectOption("4");
  await expect(page.locator(".tiePath")).not.toHaveCount(0);
  await page.screenshot({ path: info.outputPath("changes.png") });
  await page
    .locator(".relationPanel")
    .getByRole("button", { name: "校正关系" })
    .last()
    .click();
  await page.locator("dialog input[name=label]").fill("试探");
  await button(page, "保存校正").click();
  await expect(page.locator(".relationPanel")).toContainText("试探");
  await expect(page.getByLabel("起始章")).toHaveValue("4");
  expect((await current()).relations.some((r) => r.label === "试探")).toBe(
    true,
  );
  await button(page, "按势力").click();
  await button(page, "全部关系").click();
  await expect(page.locator(".contactRows button")).toHaveCount(18);
  await page.getByLabel("筛选关系").fill("左平");
  await page.locator(".contactRows button").click();
  await expect(page.locator(".relationPanel h2")).toContainText("左平");
  await button(page, "以左平为中心").click();
  await expect(page.locator(".centerDot")).toContainText("左平");
  await button(page, "回到起点").click();
  await page.locator(".moreDot").first().click();
  await expect(page.locator(".mapGroup")).toHaveCount(0);
  await button(page, "人物认知").click();
  await button(page, "补充认知").click();
  await page.getByLabel("命题").fill("信件封口");
  await page.getByLabel("获知渠道").fill("拆封");
  await page.locator("dialog textarea").fill("信封已经被打开。");
  await button(page, "保存校正").click();
  await expect(page.locator(".relationPanel")).toContainText("信件封口");
  await button(page, "档案").click();
  await button(page, "编辑档案").click();
  await page.locator("dialog input[name=aliases]").fill("泉子、山人");
  await button(page, "保存校正").click();
  await expect(page.locator(".relationPanel")).toContainText("泉子");
  await button(page, "合并人物").click();
  await page
    .locator("dialog label")
    .filter({ hasText: "朱仪" })
    .first()
    .locator("input")
    .check();
  await button(page, "确认合并人物").click();
  await expect(button(page, "拆回人物")).toBeVisible();
  expect((await current()).people.some((p) => p.name === "朱仪")).toBe(false);
  await button(page, "拆回人物").click();
  await page.locator("dialog input[type=radio]").check();
  await button(page, "确认拆回人物").click();
  await expect(page.locator(".relationPanel")).toContainText("泉子");
  await expect(button(page, "拆回人物")).toHaveCount(0);
  expect((await current()).people.some((p) => p.name === "朱仪")).toBe(true);
  await page.getByLabel("资料范围").selectOption("text");
  await page.getByLabel("截止章").selectOption("1");
  await expect(page.locator(".relationPanel")).toContainText("仅回看已写正文");
  await expect(page.locator(".relationPanel")).not.toContainText("泉子");
  await button(page, "回到查书").click();
  await button(page, "清空").click();
  await page.getByRole("button", { name: /^故事线 \d+/ }).click();
  const row = page.locator("tr").filter({ hasText: "寻找铜镜" });
  await row.locator("td button").first().click();
  await expect(row).toContainText("仅提及 2 次");
  await expect(page.locator(".threadDetail")).toContainText("重申目标");
  await page.screenshot({ path: info.outputPath("threads.png") });
  await page.getByLabel("对照寻找铜镜").check();
  await page.getByLabel("对照重修石桥").check();
  await expect(page.locator(".compareLines article")).toHaveCount(2);
  await expect(page.locator(".compareLines")).toContainText("暂停依据");
  await page.screenshot({ path: info.outputPath("compare.png") });
  await page.getByRole("button", { name: /清除对照/ }).click();
  await row.locator("td button").first().click();
  await button(page, "校正故事线").click();
  await page.locator("dialog input[name=goal]").fill("找出背面的制镜人");
  await button(page, "保存校正").click();
  await expect(page.locator(".threadDetail")).toContainText("找出背面的制镜人");
  await button(page, "拆分").click();
  await page.getByLabel("新线名称").fill("铜镜去向");
  await page.locator("dialog input[type=checkbox]").last().check();
  await button(page, "确认拆分").click();
  await expect(page.getByLabel("对照铜镜去向")).toBeAttached();
  await button(page, "合并").click();
  await page
    .locator("dialog label")
    .filter({ hasText: "铜镜去向" })
    .locator("input")
    .check();
  await button(page, "确认合并").click();
  await expect(row).toContainText("仅提及 2 次");
  await expect(page.getByLabel("对照铜镜去向")).toHaveCount(0);
  await page.getByRole("button", { name: "校正事件" }).last().click();
  await page.getByLabel("事件类型").selectOption("information");
  await page.getByLabel("事件说明").fill("查明了铸镜的日子。");
  await button(page, "保存校正").click();
  await expect(page.locator(".threadDetail")).toContainText(
    "查明了铸镜的日子。",
  );
  await expect(row).toContainText("第10章");
  await page.getByRole("button", { name: "第4卷", exact: true }).click();
  await expect(page.locator(".threadDetail")).toContainText("同期故事线");
  await button(page, "查看全部时段").click();
  await page.locator(".lineEvent .green").first().click();
  await expect(page.locator(".source mark")).toContainText("寻找铜镜");
  await button(page, "回到第12章落笔处").click();
  await expect(page.getByRole("textbox", { name: "小说正文" })).toBeFocused();
  await expect
    .poll(() => page.evaluate(() => window.getSelection()?.toString()))
    .toBe("修理旧船");
  expect(
    await page.locator(".paperScroll").evaluate((el) => el.scrollTop),
  ).toBe(y);
  await checkWindow(page);
  expect(errors).toEqual([]);
});

test("空稿、单人无关系、长姓名与窄屏", async ({ page }, info) => {
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  await page.goto("/");
  await watchWindow(page);
  await button(page, "注册新账号").click();
  await page.getByLabel("账号").fill("solo_" + randomUUID());
  await page.getByLabel("密码").fill(randomUUID());
  await button(page, "注册并进入书架").click();
  await button(page, "新书").click();
  await page.getByLabel("书名").fill("南溪");
  await button(page, "开始写作").click();
  const editor = page.getByRole("textbox", { name: "小说正文" });
  await expect(editor).toBeVisible();
  await page.keyboard.press("Meta+k");
  await page.getByRole("button", { name: /^故事线/ }).click();
  await expect(page.locator(".lineResults")).toContainText(
    "当前范围暂无匹配的故事线",
  );
  await button(page, "关闭查书").click();
  await editor.click();
  await page.keyboard.insertText("夏禾收到一封信。");
  await expect(page.getByRole("status")).toContainText("已存云端 · 版本 2");
  await button(page, "关系网 ↗").click({ timeout: 20000 });
  await expect(page.locator(".relationPanel")).toContainText(
    "暂无可展示的定向关系",
  );
  await expect(button(page, "只看变化")).toBeDisabled();
  await button(page, "档案").click();
  await button(page, "编辑档案").click();
  const long = "夏禾·南溪书院的第十七任掌灯人";
  await page.locator('dialog input[name="name"]').fill(long);
  await button(page, "保存校正").click();
  await expect(page.locator(".relationPanel > h2")).toHaveText(long);
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(page.locator(".centerDot")).toBeInViewport();
  await page.screenshot({ path: info.outputPath("solo.png") });
  for (const width of [1440, 390, 960, 390]) {
    await page.setViewportSize({ width, height: 844 });
    await checkWindow(page);
    await expect(page.locator(".centerDot")).toBeInViewport();
  }
  expect(
    await page
      .locator(".net")
      .evaluate((el) => el.scrollWidth <= el.clientWidth),
  ).toBe(true);
  await checkWindow(page);
  expect(errors).toEqual([]);
});
