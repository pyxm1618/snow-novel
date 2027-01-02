import { test, expect, type Page } from "@playwright/test";
import { randomUUID } from "node:crypto";
import { readFile, writeFile } from "node:fs/promises";

const button = (page: Page, name: string) =>
  page.getByRole("button", { name, exact: true });
const prose = (page: Page) => page.getByRole("textbox", { name: "小说正文" });
async function register(page: Page) {
  const username = "test_" + randomUUID();
  const password = randomUUID();
  await page.goto("/");
  await button(page, "注册新账号").click();
  await page.getByLabel("账号").fill(username);
  await page.getByLabel("密码").fill(password);
  await button(page, "注册并进入书架").click();
  await expect(page.getByText("我的书架")).toBeVisible();
  return { username, password };
}
async function book(page: Page) {
  const credentials = await register(page);
  await button(page, "新书").click();
  await page.getByLabel("书名").fill("白鹭来信");
  await button(page, "开始写作").click();
  await expect(prose(page)).toBeVisible();
  return credentials;
}
async function save(page: Page, text: string, n: number) {
  await prose(page).click();
  await page.keyboard.insertText(text);
  await expect(page.getByRole("status")).toHaveText("已存云端 · 版本 " + n);
}
test("中文合成事件、保存、历史恢复、查找与审稿授权", async ({ page }, info) => {
  await book(page);
  const cdp = await page.context().newCDPSession(page);
  await prose(page).click();
  await cdp.send("Input.imeSetComposition", {
    text: "yu",
    selectionStart: 2,
    selectionEnd: 2,
  });
  await cdp.send("Input.insertText", { text: "雨" });
  await page.keyboard.insertText("落在桥头，灯还亮着。");
  await page.keyboard.press("Enter");
  await page.keyboard.insertText("巷口有人收起伞。𠀀🌙");
  await expect(page.getByRole("status")).toHaveText("已存云端 · 版本 2");
  await expect(prose(page)).toContainText("雨落在桥头");
  // A saved chapter and its finished index are separate publications. Submit
  // the selection request only after this fixture's single chapter is indexed.
  await expect(page.locator(".indexHint")).toContainText("已整理 1 / 1 章", {
    timeout: 18000,
  });
  await page.screenshot({ path: info.outputPath("writing.png") });
  await page.keyboard.press("Meta+f");
  await page.getByLabel("查找本章").fill("𠀀🌙");
  await page.getByLabel("查找本章").press("Enter");
  await expect(page.getByLabel("选段工具")).toBeVisible();
  await button(page, "审选段").click();
  await expect(page.getByText("𠀀🌙", { exact: true })).toBeVisible();
  const sent = page.waitForResponse(
    (r) => r.url().endsWith("/reviews") && r.request().method() === "POST",
  );
  await button(page, "发起审稿").click();
  const blocked = await sent;
  expect(blocked.status()).toBe(200);
  expect(blocked.request().postDataJSON()).toMatchObject({
    scope: "selection",
    allow_model: false,
  });
  expect(await blocked.json()).toMatchObject({
    status: "blocked",
    usage: { calls: 0 },
  });
  await expect(page.locator(".reviewPanel")).toContainText("尚未获准");
  await page.screenshot({ path: info.outputPath("blocked.png") });
  await button(page, "关闭审稿").click();
  await button(page, "白鹭来信").click();
  await button(page, "历史版本").click();
  await page.getByRole("button", { name: /版本 1 ·/ }).click();
  page.once("dialog", (d) => d.accept());
  await button(page, "恢复为新版本").click();
  await expect(page.getByRole("status")).toHaveText("已存云端 · 版本 3");
  await expect(prose(page)).not.toContainText("桥头");
});
test("整理版在审稿提交时更新，旧请求被拒且未授权时不会自行重提", async ({
  page,
}, info) => {
  await book(page);
  await save(page, "雨声仍未停。", 2);
  await expect(page.locator(".indexHint")).toContainText("已整理 1 / 1 章", {
    timeout: 18000,
  });
  await button(page, "审稿").click();
  const panel = page.locator(".reviewPanel");
  const requests: {
    allow_model: boolean;
    revision: number;
    memory_version: number;
  }[] = [];
  await page.route("**/reviews", async (route) => {
    const req = route.request();
    if (req.method() !== "POST") return route.continue();
    const body = req.postDataJSON();
    requests.push(body);
    if (requests.length === 1) {
      const root = req.url().slice(0, -"/reviews".length);
      const correction = await page.request.post(root + "/memory/correct", {
        headers: { "X-Snow-Novel": "1" },
        data: {
          kind: "person",
          action: "create",
          name: "听雨客",
          operation_id: randomUUID(),
          revision: body.revision,
          base_version: body.memory_version,
        },
      });
      expect(correction.status()).toBe(200);
    }
    await route.continue();
  });
  const submitted = () =>
    page.waitForResponse(
      (r) => r.url().endsWith("/reviews") && r.request().method() === "POST",
    );
  const first = submitted();
  await button(page, "发起审稿").click();
  const conflict = await first;
  expect(conflict.status()).toBe(409);
  expect(conflict.headers()["x-review-reselect"]).toBe("required");
  expect(await conflict.json()).toMatchObject({
    detail: "作品目录、正文、目标或记忆已变化，请刷新并重新选择审阅范围",
  });
  await expect(panel).toContainText("重新选择审阅范围");
  await expect(button(page, "发起审稿")).toBeEnabled();
  await expect(panel.locator("[name=allow_model]")).not.toBeChecked();
  expect(requests).toHaveLength(1);
  const history = await page.request.get(conflict.url());
  expect(history.status()).toBe(200);
  expect(await history.json()).toEqual([]);
  const submittedBeforeSecondClick = requests.length;
  const second = submitted();
  await button(page, "发起审稿").click();
  const blocked = await second;
  expect(blocked.status()).toBe(200);
  expect(await blocked.json()).toMatchObject({
    status: "blocked",
    usage: { calls: 0 },
  });
  expect(requests).toHaveLength(2);
  expect(requests[1].revision).toBe(requests[0].revision);
  expect(requests[1].memory_version).toBeGreaterThan(
    requests[0].memory_version,
  );
  expect(requests.every((r) => r.allow_model === false)).toBe(true);
  await expect(panel).toContainText("尚未获准");
  await writeFile(
    info.outputPath("review-reselection.json"),
    JSON.stringify({
      first: {
        status: conflict.status(),
        detail: (await conflict.json()).detail,
      },
      submittedBeforeSecondClick,
      runCountBeforeSecondClick: (await history.json()).length,
      second: {
        status: blocked.status(),
        state: (await blocked.json()).status,
        calls: (await blocked.json()).usage.calls,
      },
      inputs: requests.map(({ revision, memory_version, allow_model }) => ({
        revision,
        memory_version,
        allow_model,
      })),
    }),
    { flag: "wx" },
  );
});
test("断网存本机、重新连线、双会话冲突不覆盖", async ({ page, browser }) => {
  const creds = await book(page);
  await page.context().setOffline(true);
  await prose(page).click();
  await page.keyboard.insertText("雨声。");
  await expect(page.getByRole("status")).toContainText("已存本机");
  await page.context().setOffline(false);
  await expect(page.getByRole("status")).toHaveText("已存云端 · 版本 2");
  const other = await browser.newPage();
  await other.goto("/");
  await other.getByLabel("账号").fill(creds.username);
  await other.getByLabel("密码").fill(creds.password);
  await button(other, "登录").click();
  await other.getByRole("button", { name: /白鹭来信/ }).click();
  await expect(prose(other)).toContainText("雨声。");
  await save(page, "屋檐。", 3);
  await prose(other).click();
  await other.keyboard.insertText("月色。");
  await other.getByRole("button", { name: /对照/ }).click();
  await expect(other.getByRole("dialog")).toContainText("屋檐。");
  await expect(other.getByRole("dialog")).toContainText("月色。");
  other.once("dialog", (d) => d.accept());
  await button(other, "采用云端稿").click();
  await expect(prose(other)).toContainText("屋檐。");
  await expect(prose(other)).not.toContainText("月色。");
  await other.close();
});
test("导入 TXT 与导出逐字复核", async ({ page }) => {
  await register(page);
  await button(page, "导入旧稿").click();
  await page.getByLabel("书名").fill("千里之外");
  await button(page, "选择稿件").click();
  const input = [
    "第一章 河灯",
    "",
    "  江上。",
    "第二章 竹林",
    "船靠了岸。",
    "",
  ].join("\r\n");
  await page.getByLabel("原稿 TXT").setInputFiles({
    name: "novel.txt",
    mimeType: "text/plain",
    buffer: Buffer.from(input),
  });
  await button(page, "导入并分章").click();
  await expect(prose(page)).toContainText("船靠了岸。");
  await button(page, "千里之外").click();
  await button(page, "保存与导出").click();
  for (const name of ["下载原件", "导出全书 TXT"]) {
    const download = page.waitForEvent("download");
    await button(page, name).click();
    expect((await readFile(await (await download).path())).toString()).toEqual(
      input,
    );
  }
});

test("组合等待不抢焦点；粘贴、空行、强调、撤销、重做与版本往返", async ({
  page,
}, info) => {
  await book(page);
  const cdp = await page.context().newCDPSession(page);
  await prose(page).click();
  await cdp.send("Input.imeSetComposition", {
    text: "xin",
    selectionStart: 3,
    selectionEnd: 3,
  });
  await page.waitForTimeout(850);
  await expect(page.getByRole("status")).not.toHaveText("已存云端 · 版本 2");
  await cdp.send("Input.insertText", { text: "新" });
  await page.keyboard.press("Enter");
  const content =
    "  一盏灯。\r\n\r\n雨后的长街，路边有一把伞。\n站台上等车的人还剩三个。\n她看见一个人从桥的那端走来。\n“你来晚了。”\n最后一班车已经走远。  ";
  await prose(page).evaluate((el, content) => {
    const clipboardData = new DataTransfer();
    clipboardData.setData("text/plain", content);
    el.dispatchEvent(
      new ClipboardEvent("paste", {
        clipboardData,
        bubbles: true,
        cancelable: true,
      }),
    );
  }, content);
  await expect(page.getByRole("status")).toHaveText("已存云端 · 版本 2");
  const paras = prose(page).locator("p");
  const expected = ["新", ...content.split(/\r?\n/)];
  expect(await paras.allTextContents()).toEqual(expected);
  await button(page, "撤销").click();
  await expect(prose(page)).not.toContainText("雨后的长街");
  await button(page, "重做").click();
  await expect(prose(page)).toContainText("雨后的长街");
  await page.keyboard.press("Meta+f");
  await page.getByLabel("查找本章").fill("一盏灯");
  await page.getByLabel("查找本章").press("Enter");
  await button(page, "加粗").click();
  await expect(prose(page).locator("strong")).toHaveText("一盏灯");
  await page.keyboard.press("Escape");
  await page.keyboard.press("ArrowRight");
  await expect(page.getByRole("status")).toContainText("已存云端");
  await button(page, "目录").click();
  await page.screenshot({ path: info.outputPath("three-column.png") });
  await page.reload();
  await page.getByRole("button", { name: /白鹭来信/ }).click();
  await expect(prose(page).locator("strong")).toHaveText("一盏灯");
  expect(await paras.allTextContents()).toEqual(expected);
});
test("关页后恢复本机稿件且不同账户不可见", async ({ page, context }) => {
  const creds = await book(page);
  await context.setOffline(true);
  await prose(page).click();
  await page.keyboard.insertText("请保留这一段。");
  await expect(page.getByRole("status")).toContainText("已存本机");
  await page.close();
  await context.setOffline(false);
  const shelf = await context.newPage();
  await shelf.goto("/");
  await expect(shelf.getByText("本机草稿", { exact: true })).toBeVisible();
  shelf.once("dialog", (d) => d.accept());
  await button(shelf, "退出").click();
  await expect(button(shelf, "登录")).toBeVisible();
  await register(shelf);
  await expect(shelf.getByText("本机草稿", { exact: true })).toHaveCount(0);
  await button(shelf, "退出").click();
  await shelf.getByLabel("账号").fill(creds.username);
  await shelf.getByLabel("密码").fill(creds.password);
  await button(shelf, "登录").click();
  await button(shelf, "恢复").click();
  await expect(prose(shelf)).toContainText("请保留这一段。");
  await expect(shelf.getByRole("status")).toHaveText("已存云端 · 版本 2");
  await shelf.reload();
  await expect(shelf.getByText("我的书架")).toBeVisible();
  await expect(shelf.getByText("本机草稿", { exact: true })).toHaveCount(0);
});
test("目录、分卷、跨章保存与作者资料", async ({ page }, info) => {
  await book(page);
  await save(page, "第一封信。", 2);
  await button(page, "目录").click();
  await button(page, "新卷").click();
  await page.getByLabel("卷名").fill("第一卷");
  await button(page, "创建").click();
  await expect(page.getByRole("button", { name: "第一卷" })).toBeVisible();
  await button(page, "新章").click();
  await page.getByRole("dialog").getByLabel("章名").fill("夜班车");
  await button(page, "创建").click();
  await expect(page.getByPlaceholder("写个章名")).toHaveValue("夜班车");
  await save(page, "第二封信。", 2);
  await button(page, "白鹭来信").click();
  await button(page, "大纲与目标").click();
  await page.getByLabel("创作目标").fill("用安静的叙述营造不安。");
  await button(page, "保存目标与大纲").click();
  await expect(
    page.getByRole("button", { name: /已保存 · 版本/ }),
  ).toBeVisible();
  await page.screenshot({ path: info.outputPath("outline.png") });
  await button(page, "关闭查书").click();
  await page.getByRole("button", { name: /第1章.*未命名/ }).click();
  await expect(prose(page)).toContainText("第一封信。");
});

test("云端已保存但回执中断时重放原操作，再按新基础版同步后续输入", async ({
  page,
}) => {
  await book(page);
  const puts: { operation_id: string; base_version: number }[] = [];
  await page.route("**/chapters/*", async (route) => {
    const request = route.request();
    if (request.method() !== "PUT") return route.continue();
    const { operation_id, base_version } = request.postDataJSON();
    puts.push({ operation_id, base_version });
    if (puts.length !== 1) return route.continue();
    const response = await route.fetch();
    expect(response.ok()).toBe(true);
    await route.abort("internetdisconnected");
  });
  await prose(page).click();
  await page.keyboard.insertText("早春。");
  await expect(
    page.getByRole("button", { name: /暂时连不上服务器/ }),
  ).toBeVisible();
  await page.keyboard.insertText("天未亮。");
  await expect(page.getByRole("status")).toContainText("已存云端 · 版本 3");
  expect(puts.map((p) => p.base_version)).toEqual([1, 1, 2]);
  expect(puts[0].operation_id).toBe(puts[1].operation_id);
  expect(puts[1].operation_id).not.toBe(puts[2].operation_id);
  await page.reload();
  await page.getByRole("button", { name: /白鹭来信/ }).click();
  await expect(prose(page)).toHaveText("早春。天未亮。");
});

test("长章查书后选区与滚动位置保持，专注模式恢复目录", async ({ page }) => {
  await book(page);
  await prose(page).click();
  const rows = Array.from(
    { length: 96 },
    (_, n) => "第" + (n + 1) + "段 一封信。",
  );
  await prose(page).evaluate((el, rows) => {
    const clipboardData = new DataTransfer();
    clipboardData.setData("text/plain", rows.join("\n"));
    el.dispatchEvent(
      new ClipboardEvent("paste", {
        clipboardData,
        bubbles: true,
        cancelable: true,
      }),
    );
  }, rows);
  await expect(page.getByRole("status")).toHaveText("已存云端 · 版本 2");
  await page.keyboard.press("Meta+f");
  await page.getByLabel("查找本章").fill("第73段");
  await page.getByLabel("查找本章").press("Enter");
  await expect(page.getByLabel("选段工具")).toBeVisible();
  const y = await page.locator(".paperScroll").evaluate((el) => el.scrollTop);
  expect(y).toBeGreaterThan(0);
  await button(page, "查这段").click();
  await expect(page.getByRole("textbox", { name: "查全书" })).toHaveValue(
    "第73段",
  );
  await button(page, "关闭查书").click();
  await expect(prose(page)).toBeFocused();
  await expect
    .poll(() => page.evaluate(() => window.getSelection()?.toString()))
    .toEqual("第73段");
  expect(
    await page.locator(".paperScroll").evaluate((el) => el.scrollTop),
  ).toEqual(y);
  await button(page, "目录").click();
  await button(page, "专注").click();
  await expect(page.getByLabel("章节目录")).not.toBeVisible();
  await button(page, "退出专注").click();
  await expect(page.getByLabel("章节目录")).toBeVisible();
});

async function returnToShelf(page: Page) {
  await button(page, "白鹭来信").click();
  await button(page, "返回书架").click();
  await expect(page.getByText("我的书架")).toBeVisible();
}
async function openWithDraft(page: Page, text: string) {
  await page.getByRole("button", { name: /白鹭来信.*进入作品/ }).click();
  const prompt = page.getByRole("dialog", { name: "本章有未同步的草稿" });
  await expect(prompt.locator("blockquote")).toHaveText(text);
  return prompt;
}
test("同标签断网稿重进、刷新、跨标签普通打开都保留独立副本", async ({
  page,
  context,
}, info) => {
  await book(page);
  await context.setOffline(true);
  await prose(page).click();
  await page.keyboard.insertText("离线稿甲。");
  await expect(page.getByRole("status")).toContainText("已存本机");
  page.once("dialog", (d) => d.accept());
  await returnToShelf(page);
  await expect(button(page, "恢复")).toBeVisible();
  await expect(button(page, "重试")).toBeVisible();
  await context.setOffline(false);
  await button(page, "重试").click();
  await openWithDraft(page, "离线稿甲。");
  await page.getByRole("button", { name: /保留草稿，打开云端版本 1/ }).click();
  await save(page, "重开后乙。", 2);
  await returnToShelf(page);
  await page.reload();
  const choice = await openWithDraft(page, "离线稿甲。");
  await page.screenshot({ path: info.outputPath("reopened.png") });
  const download = page.waitForEvent("download");
  await choice.getByText("另存 TXT").click();
  expect((await readFile(await (await download).path())).toString()).toContain(
    "离线稿甲。",
  );
  await page.getByRole("button", { name: /保留草稿，打开云端版本 2/ }).click();
  await expect(prose(page)).toHaveText("重开后乙。");
  const other = await context.newPage();
  await other.goto("/");
  await openWithDraft(other, "离线稿甲。");
  await button(other, "恢复这份草稿").click();
  await expect(prose(other)).toHaveText("离线稿甲。");
  await other.getByRole("button", { name: /对照/ }).click();
  const compare = other.getByRole("dialog");
  await expect(compare).toContainText("重开后乙。");
  await expect(compare).toContainText("离线稿甲。");
  other.once("dialog", (d) => d.accept());
  await button(other, "采用云端稿").click();
  await expect(prose(other)).toHaveText("重开后乙。");
  await other.reload();
  await openWithDraft(other, "离线稿甲。");
});

test("跨标签恢复中的旧回执不能清除原标签继续写入的新稿", async ({
  page,
  context,
}) => {
  await book(page);
  let acknowledge!: () => void;
  const waitForAck = new Promise<void>((resolve) => {
    acknowledge = resolve;
  });
  await page.route("**/chapters/*", (route) =>
    route.request().method() === "PUT"
      ? route.abort("internetdisconnected")
      : route.continue(),
  );
  await prose(page).click();
  await page.keyboard.insertText("首稿。");
  await expect(page.getByRole("button", { name: /暂时连不上/ })).toBeVisible();
  const other = await context.newPage();
  await other.goto("/");
  let wrote!: () => void;
  const serverSaved = new Promise<void>((resolve) => {
    wrote = resolve;
  });
  await other.route("**/chapters/*", async (route) => {
    if (route.request().method() !== "PUT") return route.continue();
    const response = await route.fetch();
    expect(response.ok()).toBe(true);
    wrote();
    await waitForAck;
    await route.fulfill({ response });
  });
  await button(other, "恢复").click();
  await serverSaved;
  await page.keyboard.insertText("新稿。");
  await expect(prose(page)).toHaveText("首稿。新稿。");
  await expect(page.getByRole("status")).toContainText("已存本机");
  acknowledge();
  await expect(other.getByRole("status")).toHaveText("已存云端 · 版本 2");
  await other.reload();
  await openWithDraft(other, "首稿。新稿。");
  await button(other, "恢复这份草稿").click();
  await expect(other.getByRole("status")).toHaveText("已存云端 · 版本 3");
  await expect(prose(other)).toHaveText("首稿。新稿。");
});

type HistoryFrameGate = {
  resumeRequests: () => void;
  release: () => Promise<void>;
};
type FrameWindow = Window & { __historyFrameGate?: HistoryFrameGate };

for (const action of ["撤销", "重做"] as const) {
  test(`延后的${action}不能抢占后来打开的查找框`, async ({ page }) => {
    await book(page);
    await save(page, "一盏灯。", 2);
    await page.keyboard.insertText("雨后的长街。");
    await expect(page.getByRole("status")).toHaveText("已存云端 · 版本 3");
    if (action === "重做") {
      await button(page, "撤销").click();
      await expect(prose(page)).not.toContainText("雨后的长街");
      await expect(prose(page)).toBeFocused();
    }

    // Delay only frames requested by this explicit history action. Other
    // browser work continues and the later find intent uses real focus/keys.
    await page.evaluate(() => {
      const w = window as FrameWindow;
      const request = window.requestAnimationFrame.bind(window);
      const cancel = window.cancelAnimationFrame.bind(window);
      const pending = new Map<number, FrameRequestCallback>();
      w.requestAnimationFrame = (callback) => {
        const id = request(() => {});
        pending.set(id, callback);
        return id;
      };
      w.cancelAnimationFrame = (id) => {
        pending.delete(id);
        cancel(id);
      };
      w.__historyFrameGate = {
        resumeRequests() {
          w.requestAnimationFrame = request;
        },
        release() {
          return new Promise<void>((resolve) => {
            request((time) => {
              const callbacks = [...pending.values()];
              pending.clear();
              w.cancelAnimationFrame = cancel;
              delete w.__historyFrameGate;
              for (const callback of callbacks) callback(time);
              resolve();
            });
          });
        },
      };
    });
    await button(page, action).click();
    await expect(prose(page)).toContainText("一盏灯");
    if (action === "撤销")
      await expect(prose(page)).not.toContainText("雨后的长街");
    else await expect(prose(page)).toContainText("雨后的长街");
    await page.evaluate(() =>
      (window as FrameWindow).__historyFrameGate!.resumeRequests(),
    );

    await page.keyboard.press("Meta+f");
    const find = page.getByLabel("查找本章");
    await find.fill("一盏灯");
    await expect(find).toBeFocused();
    await page.evaluate(() =>
      (window as FrameWindow).__historyFrameGate!.release(),
    );
    expect(
      await page.evaluate(() =>
        document.activeElement?.getAttribute("aria-label"),
      ),
    ).toBe("查找本章");
    await page.keyboard.press("Enter");
    await expect(page.getByLabel("选段工具")).toBeVisible();
    await button(page, "加粗").click();
    await expect(prose(page).locator("strong")).toHaveText("一盏灯");
  });
}
