import { test, expect, type Page } from "@playwright/test";
import { randomUUID } from "node:crypto";
import { readFile } from "node:fs/promises";
const button = (p: Page, name: string) =>
  p.getByRole("button", { name, exact: true });
const editor = (p: Page) => p.getByRole("textbox", { name: "小说正文" });
async function register(page: Page) {
  const credentials = {
    username: "test_" + randomUUID(),
    password: randomUUID(),
  };
  await page.goto("/");
  await button(page, "注册新账号").click();
  await page.getByLabel("账号").fill(credentials.username);
  await page.getByLabel("密码").fill(credentials.password);
  await button(page, "注册并进入书架").click();
  await expect(page.getByText("我的书架")).toBeVisible();
  return credentials;
}
async function write(page: Page, text: string, version: number) {
  await editor(page).click();
  await page.keyboard.press("Meta+ArrowRight");
  await page.keyboard.insertText(text);
  await expect(page.getByRole("status")).toHaveText(
    "已存云端 · 版本 " + version,
  );
}
async function start(page: Page, chapters?: string) {
  const credentials = await register(page);
  await button(page, chapters ? "导入旧稿" : "新书").click();
  await page.getByLabel("书名").fill("云笺");
  if (chapters) {
    await button(page, "选择稿件").click();
    await page.getByLabel("原稿 TXT").setInputFiles({
      name: "cloud.txt",
      mimeType: "text/plain",
      buffer: Buffer.from(chapters),
    });
    await button(page, "导入并分章").click();
    await expect(editor(page)).toBeVisible();
  } else {
    await button(page, "开始写作").click();
    await write(page, "潮水拍岸。", 2);
  }
  return credentials;
}
async function command(page: Page, label: string) {
  await button(page, "云笺").click();
  await button(page, label).click();
}
async function delayed(page: Page, url: string, method: string) {
  let resume!: () => void, ready!: () => void;
  const wait = new Promise<void>((r) => (resume = r));
  const received = new Promise<void>((r) => (ready = r));
  let held = false;
  await page.route(url, async (route) => {
    if (held || route.request().method() !== method) return route.continue();
    held = true;
    const response = await route.fetch();
    expect(response.ok()).toBeTruthy();
    ready();
    await wait;
    await route.fulfill({ response });
  });
  return { received, resume };
}
async function quota(page: Page) {
  await page.evaluate(() => {
    IDBObjectStore.prototype.put = () => {
      throw new DOMException("存储已满", "QuotaExceededError");
    };
  });
}
test("慢读另一章时本机写入失败不换走编辑器，云端仍可保存新输入", async ({
  page,
}) => {
  await start(page, "第一章 沙丘\n沙路。\n第二章 营地\n篝火。");
  await button(page, "目录").click();
  await quota(page);
  const delay = await delayed(page, "**/chapters/*", "GET");
  await page.getByRole("button", { name: /第1章.*沙丘/ }).click();
  await delay.received;
  await editor(page).click();
  await page.keyboard.press("Meta+ArrowRight");
  await page.keyboard.insertText("灰烬。");
  await expect(page.getByText(/本机写入失败/)).toBeVisible();
  delay.resume();
  await expect(page.getByText(/切章期间有新输入/)).toBeVisible();
  await expect(editor(page)).toContainText("灰烬。");
  await expect(page.getByRole("status")).toContainText("已存云端 · 版本 2");
  await page.reload();
  await page.getByRole("button", { name: /进入作品/ }).click();
  await expect(editor(page)).toContainText("灰烬。");
});
for (const action of ["历史版本", "新章"]) {
  test(action + "提交时保持模态窗口直到真实回执落定", async ({ page }) => {
    await start(page);
    await quota(page);
    const restore = action === "历史版本";
    const delay = await delayed(
      page,
      restore ? "**/restore" : "**/chapters",
      "POST",
    );
    await command(page, action);
    if (restore) {
      await page.getByRole("button", { name: /版本 1 ·/ }).click();
      page.once("dialog", (dialog) => dialog.accept());
      await button(page, "恢复为新版本").click();
    } else {
      await page.getByRole("dialog").getByLabel("章名").fill("滩涂");
      await button(page, "创建").click();
    }
    await delay.received;
    await page.keyboard.press("Escape");
    await expect(page.getByRole("dialog")).toBeVisible();
    await expect(button(page, "关闭")).toBeDisabled();
    delay.resume();
    await expect(page.getByRole("dialog")).toHaveCount(0);
    if (restore)
      await expect(page.getByRole("status")).toContainText("已存云端 · 版本 3");
    else await expect(page.getByPlaceholder("写个章名")).toHaveValue("滩涂");
    await expect(editor(page)).not.toContainText("潮水拍岸");
  });
}
test("在途大纲回执只确认已提交的输入，关窗后可接着保存", async ({ page }) => {
  await start(page);
  await command(page, "大纲与目标");
  const field = page.getByLabel("构思或大纲与出场条件", { exact: true });
  const hold = await delayed(page, "**/profile", "PUT");
  await field.fill("清晨过桥");
  await button(page, "保存目标与大纲").click();
  await hold.received;
  await field.fill("傍晚过桥");
  hold.resume();
  await expect(button(page, "保存目标与大纲")).toBeEnabled();
  await expect(page.getByText(/当前输入尚未保存/)).toBeVisible();
  await button(page, "关闭查书").click();
  await command(page, "大纲与目标");
  await expect(field).toHaveValue("傍晚过桥");
  await button(page, "保存目标与大纲").click();
  await expect(button(page, "已保存 · 版本 2")).toBeVisible();
  await page.reload();
  await page.getByRole("button", { name: /进入作品/ }).click();
  await command(page, "大纲与目标");
  await expect(field).toHaveValue("傍晚过桥");
});
test("草稿存储不可读取时可主动另存并打开云稿", async ({ page }) => {
  await start(page);
  await command(page, "返回书架");
  await expect(page.getByRole("button", { name: /进入作品/ })).toBeVisible();
  await page.evaluate(() => {
    IDBFactory.prototype.open = () => {
      throw new DOMException("暂不可读", "InvalidStateError");
    };
  });
  await page.getByRole("button", { name: /进入作品/ }).click();
  await expect(page.getByRole("dialog")).toContainText("无法确认");
  const download = page.waitForEvent("download");
  await button(page, "另存云端 TXT").click();
  expect((await readFile(await (await download).path())).toString()).toContain(
    "潮水拍岸",
  );
  await button(page, "打开云端版本 2").click();
  await expect(editor(page)).toContainText("潮水拍岸");
});
test("换账号锁住旧页，原账号重新验证后仍可保存未同步输入", async ({
  page,
  context,
}) => {
  const account = await start(page);
  await page.route("**/chapters/*", (r) =>
    r.request().method() === "PUT"
      ? r.abort("internetdisconnected")
      : r.continue(),
  );
  await editor(page).click();
  await page.keyboard.insertText("未交稿。");
  await expect(page.getByRole("status")).toContainText("已存本机");
  const other = await context.newPage();
  await other.goto("/");
  other.once("dialog", (dialog) => dialog.accept());
  await button(other, "退出").click();
  await expect(button(other, "登录")).toBeVisible();
  await register(other);
  await expect(button(other, "恢复")).toHaveCount(0);
  await expect(page.getByText("工作台已锁定")).toBeVisible();
  await expect(editor(page)).toHaveCount(0);
  await button(page, "验证原账号").click();
  await expect(button(page, "验证原账号")).toBeEnabled();
  await expect(editor(page)).toHaveCount(0);
  await button(other, "退出").click();
  await other.getByLabel("账号").fill(account.username);
  await other.getByLabel("密码").fill(account.password);
  await button(other, "登录").click();
  await expect(editor(page)).toContainText("未交稿。");
  await page.unroute("**/chapters/*");
  await page.keyboard.press("Meta+s");
  await expect(page.getByRole("status")).toContainText("已存云端 · 版本 3");
});
test("打开查书时确认自身保存，返回恢复选区及原焦点", async ({ page }) => {
  await start(page);
  const hold = await delayed(page, "**/chapters/*", "PUT");
  await editor(page).click();
  await page.keyboard.press("Meta+ArrowRight");
  await page.keyboard.insertText("风起了。");
  await hold.received;
  await page.keyboard.press("Shift+ArrowLeft");
  await page.keyboard.press("Shift+ArrowLeft");
  await page.keyboard.press("Meta+k");
  await expect(button(page, "关闭查书")).toBeVisible();
  hold.resume();
  await button(page, "关闭查书").click();
  await expect(page.getByRole("status")).toContainText("已存云端 · 版本 3");
  await expect(editor(page)).toBeFocused();
  expect(await page.evaluate(() => getSelection()?.toString())).toBe("了。");
});
test("段内角色跳转先限引文，作者选择后才读完整章", async ({ page }) => {
  await start(page, "第一章 春灯\n北舟看见白纸船。北舟本名云晖。");
  await expect(page.locator(".indexHint")).toContainText("已整理 1 / 1", {
    timeout: 18000,
  });
  await page.keyboard.press("Meta+f");
  await page.getByLabel("查找本章").fill("白纸船");
  await page.getByLabel("查找本章").press("Enter");
  await button(page, "查这段").click();
  await button(page, "问这本书").click();
  await page.getByLabel("改为截至本章选段末尾").check();
  const roles = page.getByLabel("视角");
  await expect(roles).toContainText("北舟");
  await expect(roles).not.toContainText("云晖");
  await roles.selectOption({ index: 1 });
  const grant = page.locator(".materials [name=allow_model]");
  await grant.check();
  await page.getByLabel("想查证什么").fill("纸船");
  await expect(grant).not.toBeChecked();
  await button(page, "只查原文与证据").click();
  const chapterReads: string[] = [];
  page.on("request", (r) => {
    if (r.url().includes("/chapters/")) chapterReads.push(r.url());
  });
  await page.locator(".materials .quote").first().click();
  const source = page.locator(".source");
  await expect(source.locator("mark")).toContainText("白纸船");
  await expect(source).not.toContainText("云晖");
  expect(chapterReads).toHaveLength(0);
  await source.getByRole("button", { name: /切换到作者视角/ }).click();
  await expect(source).toContainText("云晖");
  expect(chapterReads).toHaveLength(1);
  await source.getByRole("button", { name: /落笔处/ }).click();
  await expect(editor(page)).toBeFocused();
  expect(await page.evaluate(() => getSelection()?.toString())).toBe("白纸船");
});
test("同一称呼指向两人时保持正文可查，不能当作单一视角", async ({ page }) => {
  await start(
    page,
    "第一章 赴宴\n锦书又名南客。\n南客看见竹叶。\n第二章 归途\n迟风又名南客。\n南客听见笛声。",
  );
  await expect(page.locator(".indexHint")).toContainText("已整理 2 / 2", {
    timeout: 18000,
  });
  await page.keyboard.press("Meta+k");
  await button(page, "问这本书").click();
  const role = page.getByLabel("视角");
  await expect(
    role.locator("option").filter({ hasText: /南客.*身份待核/ }),
  ).toBeDisabled();
  await expect(page.locator(".materials")).toContainText("不能合并为同一人物");
  await page.getByLabel("想查证什么").fill("南客");
  await button(page, "只查原文与证据").click();
  await expect(page.locator(".materials .quote").first()).toBeVisible();
});
test("移卷后按当前归属查原文，联动已打开的审稿表单且逐次授权", async ({
  page,
  context,
}) => {
  await start(
    page,
    "第一卷 清晨\n第一章 邮局\n雨停了。\n第二卷 夜晚\n第二章 森林\n海棠开放。",
  );
  await expect(page.locator(".indexHint")).toContainText("已整理 2 / 2", {
    timeout: 18000,
  });
  await button(page, "审稿").click();
  const panel = page.locator(".reviewPanel");
  const box = panel.locator('[name="allow_model"]');
  await panel.getByLabel("审读对象").selectOption("volume");
  const choice = panel.getByLabel("选卷");
  await expect(choice.locator("option:checked")).toContainText("夜晚");
  await box.check();
  await command(page, "调整章节顺序");
  await page.getByLabel("移入").selectOption({ index: 1 });
  await page.getByLabel("全书新章序").fill("2");
  await button(page, "移动").click();
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await expect(page.locator(".paper")).toContainText("清晨");
  await expect(choice.locator("option:checked")).toContainText("清晨");
  await expect(box).not.toBeChecked();
  await page.keyboard.press("Meta+k");
  await button(page, "本卷").click();
  await page
    .getByLabel("查全书", { exact: true })
    .filter({ visible: true })
    .last()
    .fill("海棠");
  await expect(page.locator(".results .quote").first()).toContainText("海棠");
  await button(page, "关闭查书").click();
  await box.check();
  await choice.selectOption({ index: 1 });
  await expect(box).not.toBeChecked();
  await choice.selectOption({ index: 0 });
  await box.check();
  await panel.locator("[name=max_tokens]").fill("40000");
  await expect(box).not.toBeChecked();
  await box.check();
  await panel.locator("[name=chapter_type]").fill("场景");
  await expect(box).not.toBeChecked();
  await box.check();
  await write(page, "门外。", 2);
  await expect(box).not.toBeChecked();
  const other = await context.newPage();
  await other.goto("/");
  await other.getByRole("button", { name: /进入作品/ }).click();
  await expect(editor(other)).toContainText("门外");
  await box.check();
  await command(other, "调整章节顺序");
  await other.getByLabel("移入").selectOption({ index: 0 });
  await button(other, "移动").click();
  await expect(other.getByRole("dialog")).toHaveCount(0);
  await page.bringToFront();
  await expect(choice.locator("option:checked")).toContainText("未分卷", {
    timeout: 15000,
  });
  await expect(box).not.toBeChecked();
  await expect(editor(page)).toContainText("门外");
});
test("独立重试与复审授权仅对所见版本和预算有效", async ({ page }) => {
  await start(page);
  await button(page, "审稿").click();
  await button(page, "发起审稿").click();
  const panel = page.locator(".reviewPanel");
  await panel.getByText("授权与重试").click();
  await panel.locator("[name=allow_model]").check();
  await panel.locator("[name=max_tokens]").fill("200");
  await expect(panel.locator("[name=allow_model]")).not.toBeChecked();
  await write(page, "第一稿。", 3);
  await panel.getByText("按现稿重新审阅", { exact: true }).click();
  await panel.locator("[name=allow_model]").check();
  await write(page, "第二稿。", 4);
  await expect(panel.locator("[name=allow_model]")).not.toBeChecked();
  const pending = page.waitForRequest((r) => r.url().endsWith("/rereview"));
  await button(page, "发起复审").click();
  expect((await pending).postDataJSON()).toMatchObject({
    allow_model: false,
    version: 4,
  });
});
test("提交前等待目录时范围变化会终止旧许可，后续请求另行确认", async ({
  page,
}) => {
  await start(page);
  await expect(page.locator(".indexHint")).toContainText("已整理 1 / 1", {
    timeout: 18000,
  });
  await button(page, "审稿").click();
  const panel = page.locator(".reviewPanel");
  const permit = panel.locator("[name=allow_model]");
  const posts: unknown[] = [];
  await page.route("**/reviews", async (route) => {
    if (route.request().method() !== "POST") return route.continue();
    posts.push(route.request().postDataJSON());
    await route.abort();
  });
  const delay = await delayed(page, "**/api/books/*", "GET");
  await permit.check();
  await button(page, "发起审稿").click();
  await delay.received;
  await panel.getByLabel("可查资料").selectOption("book");
  delay.resume();
  await expect(panel).toContainText("重新确认");
  await expect(permit).not.toBeChecked();
  expect(posts).toEqual([]);
  await button(page, "发起审稿").click();
  await expect.poll(() => posts.length).toBe(1);
  expect(posts[0]).toMatchObject({
    allow_model: false,
    context: "book",
    revision: expect.any(Number),
    memory_version: expect.any(Number),
  });
});
test("审稿 POST 前发生真实资料换版时拒绝旧请求，重核后只用新的范围", async ({
  page,
}) => {
  await start(page);
  await expect(page.locator(".indexHint")).toContainText("已整理 1 / 1", {
    timeout: 18000,
  });
  await button(page, "审稿").click();
  const panel = page.locator(".reviewPanel");
  const permit = panel.locator("[name=allow_model]");
  const requests: {
    revision: number;
    memory_version: number;
    allow_model: boolean;
  }[] = [];
  await page.route("**/reviews", async (route) => {
    const req = route.request();
    if (req.method() !== "POST") return route.continue();
    requests.push(req.postDataJSON());
    if (requests.length === 1) {
      const base = req.url().slice(0, -"/reviews".length);
      const book = await (await page.request.get(base)).json();
      const upload = await page.request.put(base + "/profile", {
        headers: { "X-Snow-Novel": "1" },
        data: {
          operation_id: randomUUID(),
          base_version: book.profile_version,
          profile: { ...book.profile, goal: "只看沙丘上留下的痕迹" },
        },
      });
      expect(upload.status()).toBe(200);
    }
    await route.continue();
  });
  const first = page.waitForResponse(
    (r) => r.url().endsWith("/reviews") && r.request().method() === "POST",
  );
  await button(page, "发起审稿").click();
  const conflict = await first;
  expect(conflict.status()).toBe(409);
  expect(conflict.headers()["x-review-reselect"]).toBe("required");
  await expect(panel).toContainText("重新选择审阅范围");
  await expect(panel.getByLabel("本次创作目标")).toHaveValue(
    "只看沙丘上留下的痕迹",
  );
  await expect(permit).not.toBeChecked();
  expect(requests).toHaveLength(1);
  const next = page.waitForResponse(
    (r) => r.url().endsWith("/reviews") && r.request().method() === "POST",
  );
  await button(page, "发起审稿").click();
  expect((await next).status()).toBe(200);
  expect(requests).toHaveLength(2);
  expect(requests[1].revision).toBeGreaterThan(requests[0].revision);
  expect(requests[1].allow_model).toBe(false);
  await expect(panel).toContainText("尚未获准");
});

for (const [name, label, bookValue] of [
  ["goal", "目标", "让人物的停顿显得自然"],
  ["criteria", "标准", "注意叙述视角变化"],
]) {
  test(
    "恢复书级" + label + "撤销在途许可，反复修改仍保留本次用量上限",
    async ({ page }) => {
      await start(page);
      await command(page, "大纲与目标");
      await page
        .getByLabel(name === "goal" ? "创作目标" : "自定评价标准", {
          exact: true,
        })
        .fill(bookValue);
      await button(page, "保存目标与大纲").click();
      await expect(button(page, "已保存 · 版本 1")).toBeEnabled();
      await button(page, "关闭查书").click();
      await expect(page.locator(".indexHint")).toContainText("已整理 1 / 1", {
        timeout: 18000,
      });
      await button(page, "审稿").click();
      const panel = page.locator(".reviewPanel");
      const limit = panel.locator("[name=max_tokens]");
      const approve = panel.locator("[name=allow_model]");
      const field = panel.locator("[name=" + name + "]");
      const send = button(page, "发起审稿");
      const restore = button(page, "恢复书级" + label);
      const posts: Record<string, unknown>[] = [];
      await page.route("**/reviews", async (route) => {
        if (route.request().method() !== "POST") return route.continue();
        posts.push(route.request().postDataJSON());
        await route.abort("failed");
      });
      await limit.fill("2000");
      await approve.check();
      await field.fill("留意对话里的弦外之音");
      await expect(approve).not.toBeChecked();
      await expect(limit).toHaveValue("2000");
      await approve.check();
      await restore.click();
      await expect(approve).not.toBeChecked();
      await expect(field).toHaveValue(bookValue);
      await expect(limit).toHaveValue("2000");
      for (const reset of [true, false]) {
        await field.fill("旧条件");
        const delayedRead = await delayed(page, "**/api/books/*", "GET");
        await approve.check();
        await send.click();
        await delayedRead.received;
        if (reset) await restore.click();
        else await field.fill("更新后的本轮条件");
        delayedRead.resume();
        await expect(send).toBeEnabled();
        await expect(panel.getByRole("alert")).toContainText("重新确认");
        await expect(field).toHaveValue(reset ? bookValue : "更新后的本轮条件");
        await expect(approve).not.toBeChecked();
        await expect(limit).toHaveValue("2000");
        expect(posts).toEqual([]);
      }
      await send.click();
      await expect(send).toBeEnabled();
      expect(posts).toHaveLength(1);
      expect(posts[0]).toMatchObject({
        allow_model: false,
        max_tokens: 2000,
        [name]: name === "goal" ? "更新后的本轮条件" : ["更新后的本轮条件"],
      });
      await restore.click();
      await limit.fill("1700");
      await approve.check();
      await send.click();
      await expect(send).toBeEnabled();
      expect(posts).toHaveLength(2);
      expect(posts[1]).toMatchObject({ allow_model: true, max_tokens: 1700 });
      expect(posts[1]).not.toHaveProperty(name);
      await expect(approve).not.toBeChecked();
      await expect(limit).toHaveValue("1700");
    },
  );
}

test("选段与切换审读模式不放大额度，新书与新账号不复用本次额度", async ({
  page,
}) => {
  await start(page);
  await button(page, "审稿").click();
  const panel = page.locator(".reviewPanel");
  const limit = panel.locator("[name=max_tokens]");
  const approve = panel.locator("[name=allow_model]");
  await limit.fill("1300");
  await approve.check();
  await panel.getByLabel("审读方式").selectOption("reader");
  await expect(approve).not.toBeChecked();
  await expect(limit).toHaveValue("1300");
  await approve.check();
  await page.keyboard.press("Meta+f");
  await page.getByLabel("查找本章").fill("拍岸");
  await page.getByLabel("查找本章").press("Enter");
  await button(page, "审选段").click();
  await expect(panel.locator("blockquote")).toHaveText("拍岸");
  await expect(approve).not.toBeChecked();
  await expect(limit).toHaveValue("1300");
  await command(page, "返回书架");
  await button(page, "新书").click();
  await page.getByLabel("书名").fill("远山");
  await button(page, "开始写作").click();
  await button(page, "审稿").click();
  await expect(limit).toHaveValue("200000");
  await limit.fill("1600");
  await button(page, "远山").click();
  await button(page, "返回书架").click();
  await button(page, "退出").click();
  await expect(button(page, "登录")).toBeVisible();
  await start(page);
  await button(page, "审稿").click();
  await expect(limit).toHaveValue("200000");
  await expect(approve).not.toBeChecked();
});
