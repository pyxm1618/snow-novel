import { expect, test, type Page } from "@playwright/test";
import { randomUUID } from "node:crypto";

const button = (page: Page, name: string) =>
  page.getByRole("button", { name, exact: true });

async function indexedChapter(page: Page, text: string) {
  await page.goto("/");
  await button(page, "注册新账号").click();
  const username = "book_" + randomUUID();
  const password = randomUUID();
  await page.getByLabel("账号").fill(username);
  await page.getByLabel("密码").fill(password);
  await button(page, "注册并进入书架").click();
  await button(page, "新书").click();
  await page.getByLabel("书名").fill("候潮");
  await button(page, "开始写作").click();
  await page.getByRole("textbox", { name: "小说正文" }).click();
  await page.keyboard.insertText(text);
  await expect(page.getByRole("status")).toHaveText("已存云端 · 版本 2");
  await expect(page.locator(".indexHint")).toContainText("已整理 1 / 1", {
    timeout: 18000,
  });
  return { username, password };
}

test("全书可翻页查到章节推断，取消或记录已失效时不误报移除成功", async ({
  page,
}) => {
  await indexedChapter(page, "景秋决定等船。");
  const ids = Array.from({ length: 25 }, () => randomUUID());
  // The page is deliberately out of date. The correction itself goes to the real API.
  await page.route("**/memory?section=all&page=1&*", async (route) => {
    const response = await route.fetch();
    expect(response.ok()).toBeTruthy();
    const view = await response.json();
    const chapter_id = view.page_info.chapter_ids[0];
    view.goals = ids.map((id, index) => ({
      id,
      chapter_id,
      kind: "实写推断",
      title: "推测" + (index + 1),
      summary: "等待渡船",
      evidence: [],
    }));
    view.goals.push({
      id: randomUUID(),
      kind: "作者目标",
      title: "明确要求",
      summary: "保持留白",
      evidence: [],
    });
    await route.fulfill({ response, json: view });
  });
  await button(page, "候潮").click();
  await button(page, "大纲与目标").click();
  const records = page.locator(".planCompare article");
  await expect(records).toHaveCount(24);
  await page
    .getByRole("navigation", { name: "目标与推断分页" })
    .getByText("下一页")
    .click();
  await expect(records).toHaveCount(2);
  await expect(
    records.filter({ hasText: "明确要求" }).getByText("移除推断"),
  ).toHaveCount(0);
  const item = records.filter({ hasText: "推测25" });
  let writes = 0;
  page.on("request", (request) => {
    if (request.url().endsWith("/memory/correct")) writes++;
  });
  page.once("dialog", (dialog) => dialog.dismiss());
  await item.getByRole("button", { name: "移除推断" }).click();
  await expect(item).toBeVisible();
  expect(writes).toBe(0);
  const result = page.waitForResponse((r) =>
    r.url().endsWith("/memory/correct"),
  );
  page.once("dialog", (dialog) => dialog.accept());
  await item.getByRole("button", { name: "移除推断" }).click();
  const response = await result;
  expect(response.status()).toBe(404);
  expect(response.request().postDataJSON()).toMatchObject({
    kind: "goals",
    action: "dismiss",
    id: ids[24],
    base_version: expect.any(Number),
    revision: expect.any(Number),
  });
  await expect(item.getByRole("alert")).toContainText("原记录已不在当前书稿");
  await expect(item.getByRole("button", { name: "移除推断" })).toBeEnabled();
  expect(writes).toBe(1);
});

test("查全书的世界与时间保留条件，不把时间状语显示成已复原的物件", async ({
  page,
}, info) => {
  const rule = "炎玉扣有一条例外，月圆时会自动复原。";
  await indexedChapter(page, rule);
  await page
    .getByRole("button", { name: /查全书/ })
    .first()
    .click();
  await page
    .getByRole("button", { name: /世界与时间/ })
    .first()
    .click();
  await expect(
    page.getByRole("heading", { name: rule, exact: true }),
  ).toBeVisible();
  await expect(
    page.getByRole("heading", { name: "月圆时会自动", exact: true }),
  ).toHaveCount(0);
  await expect(
    page.locator("article.entry").filter({ hasText: rule }),
  ).toHaveCount(1);
  await page.screenshot({ path: info.outputPath("world-rule.png") });
  const card = page.locator("article.entry").filter({ hasText: rule });
  await expect(card.locator(":scope > small")).toContainText("世界规则");
  await expect(card.locator(":scope > p")).toHaveCount(0);
  await expect(card.locator(".quote span")).toHaveText(rule);
  await card.getByText("校正", { exact: true }).click();
  await expect(card.getByLabel("说明")).toHaveValue(rule);
});

test("世界记录保留反证跳转、作者原文与校正值", async ({ page }, info) => {
  const denial = "这话是假的。";
  const manuscript =
    "第一天，唯一的青铜鼎摔碎了。第六天，唯一的青铜鼎完好无损。" +
    denial +
    "rule 是暗号。";
  const account = await indexedChapter(page, manuscript);
  const openWorld = async () => {
    await page
      .getByRole("button", { name: /查全书/ })
      .first()
      .click();
    await page
      .getByRole("button", { name: /世界与时间/ })
      .first()
      .click();
  };
  await openWorld();
  const cards = page.locator(".materials article.entry");
  const denied = cards.filter({ hasText: "反证" });
  await expect(denied.locator(".quote span")).toHaveText([
    "第六天，唯一的青铜鼎完好无损。",
    denial,
  ]);
  await page.screenshot({ path: info.outputPath("counter.png") });
  await denied.locator(".quote").last().click();
  await expect(page.locator(".source mark")).toHaveText(denial);
  await page.screenshot({ path: info.outputPath("jump.png") });
  await button(page, "回到第1章落笔处").click();
  await openWorld();
  const first = cards.filter({ hasText: "摔碎了" });
  await expect(first.locator(":scope > small")).toContainText("物件");
  await first.getByText("校正", { exact: true }).click();
  await expect(first.getByLabel("作者判断")).toHaveValue("已毁坏");
  await first.getByLabel("说明").fill("rule · restored");
  const saved = page.waitForResponse((r) =>
    r.url().endsWith("/memory/correct"),
  );
  await first.getByRole("button", { name: "保存" }).click();
  const response = await saved;
  expect(response.ok()).toBeTruthy();
  expect(response.request().postDataJSON()).toMatchObject({
    state: "destroyed",
    summary: "rule · restored",
  });
  await expect(first.locator(":scope > p").first()).toHaveText(
    "rule · restored",
  );
  const signInAgain = async () => {
    await page.reload();
    await button(page, "退出").click();
    await page.getByLabel("账号").fill(account.username);
    await page.getByLabel("密码").fill(account.password);
    await button(page, "登录").click();
    await page.getByRole("button", { name: /进入作品/ }).click();
    await openWorld();
  };
  await signInAgain();
  await expect(first.locator(":scope > p").first()).toHaveText(
    "rule · restored",
  );
  await page.screenshot({ path: info.outputPath("summary.png") });
  await expect(first.locator(":scope > small")).toContainText("已毁坏");
  if (!(await first.getByLabel("作者判断").isVisible()))
    await first.getByText("校正", { exact: true }).click();
  const checkJudgment = async (text: string) => {
    await first.getByLabel("作者判断").fill(text);
    await first.getByRole("button", { name: /保存/ }).click();
    await expect(first.locator(":scope > small")).toContainText(text);
    await signInAgain();
    await expect(first.locator(":scope > small")).toContainText(text);
    await first.getByText("校正", { exact: true }).click();
    await expect(first.getByLabel("作者判断")).toHaveValue(text);
  };
  await expect(first.getByLabel("作者判断")).toHaveValue("已毁坏");
  await checkJudgment("destroyed");
  await checkJudgment("unclassified");
  await first.getByLabel("作者判断").fill("restored");
  await first.getByRole("button", { name: /保存/ }).click();
  await expect(first.locator(":scope > small")).toContainText("restored");
  await signInAgain();
  await expect(first.locator(":scope > small")).toContainText("restored");
  await page.screenshot({ path: info.outputPath("author.png") });
  await first.locator(".quote").click();
  await expect(page.locator(".source mark")).toHaveText(
    "第一天，唯一的青铜鼎摔碎了。",
  );
  await expect(page.getByRole("textbox", { name: "小说正文" })).toHaveText(
    manuscript,
  );
});
