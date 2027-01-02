import { expect, test, type Locator, type Page } from "@playwright/test";
import { randomUUID } from "node:crypto";

const manuscript = "积雪压低了廊檐，门边的铃铛还在响。她抬头看了看，停在门口。";
const judgments = [
  "铃声和迟迟没有跨过门槛的脚步，让人先意识到她在犹豫",
  "门里的动静能否改变她的选择，读者还缺少判断的依据",
  "积雪让人看见屋檐的重量，停顿又把这份重量转到了人物身上",
];

async function openReport(
  page: Page,
  count: number,
  partial = false,
  extraGaps: string[] = [],
) {
  const button = (name: string) =>
    page.getByRole("button", { name, exact: true });
  await page.goto("/");
  await button("注册新账号").click();
  await page.getByLabel("账号").fill("test_" + randomUUID());
  await page.getByLabel("密码").fill(randomUUID());
  await button("注册并进入书架").click();
  await button("新书").click();
  await page.getByLabel("书名").fill("门前的雪");
  await button("开始写作").click();
  const firstSave = page.waitForRequest(
    (r) => r.method() === "PUT" && r.url().includes("/chapters/"),
  );
  await page.getByRole("textbox", { name: "小说正文" }).click();
  await page.keyboard.insertText(manuscript);
  await expect(page.getByRole("status")).toHaveText("已存云端 · 版本 2");
  await expect(page.locator(".indexHint")).toContainText("已整理 1 / 1", {
    timeout: 18000,
  });

  const firstChapter = (await firstSave).url();
  if (partial) {
    await button("目录").click();
    await button("新章").click();
    await page.getByRole("dialog").getByLabel("章名").fill("铃声");
    await button("创建").click();
    await expect(page.getByPlaceholder("写个章名")).toHaveValue("铃声");
    await page.getByRole("textbox", { name: "小说正文" }).click();
    await page.keyboard.insertText("她终于跨过了门槛。");
    await expect(page.getByRole("status")).toHaveText("已存云端 · 版本 2");
    await expect(page.locator(".indexHint")).toContainText("已整理 2 / 2", {
      timeout: 18000,
    });
  }

  // Use an unapproved request as the envelope for a synthetic display fixture.
  await page.route("**/reviews", async (route) => {
    if (route.request().method() !== "POST") return route.continue();
    expect(route.request().postDataJSON().allow_model).toBe(false);
    const report = await (await route.fetch()).json();
    expect(report.status).toBe("blocked");

    const chapter = await (await page.request.get(firstChapter)).json();
    expect(chapter.paragraphs[0].text).toBe(manuscript);
    if (partial) expect(report.chapter_id).not.toBe(chapter.id);
    else expect(report.chapter_id).toBe(chapter.id);
    const findings = judgments.slice(0, count).map((judgment, i) => ({
      id: "passage-" + i,
      judgment,
      status: "verified",
      kind: i === 1 ? "revisit" : "keep",
      route: ["literary", "commercial", "free"][i],
      dimension: "门前停顿",
      effect:
        "门外的声音始终没有停下，人的动作却突然中断，读者会猜测门里有什么。",
      condition:
        "若此处想让读者先感到她难以抉择，随后才知道原因，这一层反差才成立。",
      priority_reason:
        "这处动作决定读者对开门之后的期待，也影响他们会如何理解下一场对话。",
      cost: "删掉听见铃声后的停顿，下一次抬头就只交代视线方向，失去犹豫的意味。",
      alternative: "她也可能只是听见了铃声。",
      direction: "检查铃声前后脚步的变化。",
      evidence: [
        {
          chapter_id: chapter.id,
          paragraph_id: chapter.paragraphs[0].id,
          version: chapter.version,
          start: 0,
          end: manuscript.length,
          quote: manuscript,
        },
      ],
      counter: [],
      reason: "已核对门口的动作。",
      ...(partial && {
        judgment: i ? "脚步停在门口。" : "句式简洁。",
        effect: "短句加快节奏。",
        condition: "若要呈现紧迫感。",
        priority_reason: "开篇速度影响阅读。",
        cost: "扩写会拖慢节奏。",
      }),
    }));
    await route.fulfill({
      json: {
        ...report,
        findings,
        first_screen: findings.map((f) => f.id),
        front: findings.map((f) => ({ ...f, quote: manuscript })),
        report_revision: 1,
        stage: "published",
        error: null,
        status: count && !partial ? "complete" : "partial",
        gaps: partial
          ? [
              "连载吸引力 暂无有效评分。评分理由对同一动作的肯否与事实前提相反，请对照引文复核。",
              ...extraGaps,
            ]
          : count
            ? extraGaps
            : ["缺少经核实的判断", ...extraGaps],
      },
    });
  });
  await button("审稿").click();
  await button("发起审稿").click();
  const panel = page.locator(".reviewPanel");
  await expect(panel.locator(".report")).toBeVisible();
  await expect(panel.locator(".report > .critique")).toHaveCount(count);
  await page.evaluate(() => document.fonts.ready);
  return panel;
}

async function expectFirstScreen(panel: Locator) {
  await expect
    .poll(() =>
      panel.evaluate((el) => {
        const box = el.getBoundingClientRect();
        const fields = [
          ...el.querySelectorAll<HTMLElement>(
            ".report > .critique > :is(h3,h4,p), .critique > .citation, .critique > .citation button, .critique > details > summary",
          ),
        ];
        return {
          top: el.scrollTop,
          hidden: fields
            .filter((f) => {
              const rect = f.getBoundingClientRect();
              const hit = document.elementFromPoint(
                rect.x + rect.width / 2,
                rect.y + rect.height / 2,
              );
              return (
                rect.bottom > box.bottom ||
                rect.top < box.top ||
                rect.left < box.left ||
                rect.right > box.right ||
                f.scrollWidth > f.clientWidth + 1 ||
                f.scrollHeight > f.clientHeight + 1 ||
                !hit ||
                !f.contains(hit)
              );
            })
            .map((f) => f.innerText),
        };
      }),
    )
    .toEqual({ top: 0, hidden: [] });
}

test("三条完整判断的文字、取舍和操作入口在桌面首屏均可见可点", async ({
  page,
}, info) => {
  await page.setViewportSize({ width: 1366, height: 768 });
  const panel = await openReport(page, 3);
  const cards = panel.locator(".report > .critique");
  for (const [width, height] of [
    [1366, 768],
    [1440, 900],
    [1280, 720],
    [1280, 640],
    [1024, 768],
  ]) {
    await page.setViewportSize({ width, height });
    await expectFirstScreen(panel);
    await page.screenshot({
      path: info.outputPath(`review-${width}x${height}.png`),
    });
  }
  await expect(cards.locator("h4")).toHaveText(judgments);
  const third = cards.last();
  await panel.getByRole("button", { name: "并排写作" }).click();
  await expect(panel).not.toHaveClass(/expandedReport/);
  await expect(cards.locator("h4")).toHaveText(judgments);
  await panel.getByRole("button", { name: "展开报告" }).click();
  await expect(third.locator(".discuss summary")).toBeInViewport({ ratio: 1 });
  await third.locator(".citation button").click();
  await expect(page.locator(".source mark")).toHaveText(manuscript);
  await page
    .locator(".source")
    .getByRole("button", { name: /落笔处/ })
    .click();
  await third.locator(".reasoning summary").click();
  await expect(third.locator(".reasoning .quote")).toContainText(manuscript);
  await page.screenshot({ path: info.outputPath("third-evidence.png") });
  await third.locator(".discuss summary").click();
  await expect(third.getByLabel("讨论方式")).toHaveValue("challenge");
  await expect(third.locator("textarea[name=message]")).toBeVisible();
  await expect(third.locator("input[name=allow_model]")).not.toBeChecked();
  for (const width of [1024, 768, 390]) {
    await page.setViewportSize({ width, height: 768 });
    await expect
      .poll(() => panel.evaluate((el) => el.scrollWidth - el.clientWidth))
      .toBe(0);
    await third.locator("textarea[name=message]").fill("她为什么停下？");
    await expect(third.getByText("提交追问", { exact: true })).toBeEnabled();
    await page.screenshot({
      path: info.outputPath(`third-challenge-${width}.png`),
    });
  }
});

for (const count of [0, 1, 2]) {
  test(`主判断 ${count} 条时保留原先的报告和取证操作`, async ({ page }) => {
    const panel = await openReport(page, count);
    if (!count) {
      await expect(panel).toContainText("缺少经核实的判断");
      return;
    }
    const cards = panel.locator(".report > .critique");
    await expect(cards.locator("h4")).toHaveText(judgments.slice(0, count));
    await cards.last().locator(".reasoning summary").click();
    await expect(cards.last().locator(".reasoning .quote")).toContainText(
      manuscript,
    );
  });
}

test("缩小桌面窗口后双卡保留未评分说明、完整判断和跨章原文，尊重并排选择", async ({
  page,
}, info) => {
  const panel = await openReport(page, 2, true);
  const last = panel.locator(".report > .critique").last();
  await expect(panel).not.toHaveClass(/expandedReport/);
  await expectFirstScreen(panel);
  for (const height of [720, 640, 900]) {
    await page.setViewportSize({ width: height === 900 ? 1440 : 1280, height });
    await expectFirstScreen(panel);
    await expect(panel.getByText(/连载吸引力 暂无有效评分/)).toBeInViewport({
      ratio: 1,
    });
    await expect(last.locator(".trade")).toContainText("扩写会拖慢节奏。");
    await page.screenshot({
      path: info.outputPath("double-" + height + ".png"),
    });
    if (height === 640) {
      await last.locator(".citation button").click();
      await expect(page.locator(".source mark")).toHaveText(manuscript);
      await page.screenshot({ path: info.outputPath("cross-chapter.png") });
      await page
        .locator(".source")
        .getByRole("button", { name: /落笔处/ })
        .click();
    }
  }
  await panel.getByRole("button", { name: "并排写作" }).click();
  await page.setViewportSize({ width: 1280, height: 640 });
  await expect(panel).not.toHaveClass(/expandedReport/);
  await last.locator(".reasoning summary").click();
  await last.locator(".discuss summary").click();
  const message = last.locator("textarea[name=message]");
  await message.fill("她为什么停下？");
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.setViewportSize({ width: 1280, height: 720 });
  await expect(message).toBeFocused();
  await expect(message).toHaveValue("她为什么停下？");
  await expect(last.locator(".reasoning")).toHaveAttribute("open", "");
  await expect(panel).not.toHaveClass(/expandedReport/);
});

test("多条待核记录不挡已核首屏，键盘展开后保留全记录和原文跳转", async ({
  page,
}, info) => {
  const gaps = Array.from(
    { length: 8 },
    (_, i) =>
      "独立查证记录 " +
      (i + 1) +
      (i === 1 ? " · 尚须核对原文上下段，不能认定事实。" : " · 暂待核实"),
  );
  const panel = await openReport(page, 2, true, gaps);
  const disclosure = panel.locator(".gapDisclosure");
  const summary = disclosure.locator(":scope > summary");
  await expect(disclosure).toHaveCount(1);
  await expect(summary).toContainText("待核与限制记录 · 9 条");
  await expect(panel.getByText(/本次仅完成部分审读/)).toBeVisible();
  await expect(disclosure).not.toHaveAttribute("open");
  await expectFirstScreen(panel);
  await page.screenshot({ path: info.outputPath("many-gaps-first.png") });
  await summary.focus();
  await summary.press("Enter");
  await expect(disclosure).toHaveAttribute("open", "");
  for (const gap of gaps)
    await expect(disclosure.getByText(gap, { exact: true })).toBeVisible();
  await expect(disclosure.getByText(/连载吸引力 暂无有效评分/)).toBeVisible();
  await summary.press("Space");
  await expect(disclosure).not.toHaveAttribute("open");
  await expectFirstScreen(panel);
  await panel.locator(".report > .critique .citation button").first().click();
  await expect(page.locator(".source mark")).toHaveText(manuscript);
});
