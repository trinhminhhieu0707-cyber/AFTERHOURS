import { expect, test } from "@playwright/test";
import { LoginPage } from "./pages/LoginPage";
import { WritePage } from "./pages/WritePage";

test.describe("E2E-03: Unsent Letters, zero browser draft persistence & zero third-party requests", () => {
  test("never persists writing draft in localStorage/sessionStorage and makes zero third-party requests", async ({
    page,
  }) => {
    const thirdPartyUrls: string[] = [];
    page.on("request", (req) => {
      const url = new URL(req.url());
      if (url.hostname !== "127.0.0.1" && url.hostname !== "localhost") {
        thirdPartyUrls.push(req.url());
      }
    });

    const loginPage = new LoginPage(page);
    await loginPage.goto();
    await loginPage.clickDemoLogin();
    await page.waitForURL(/\/tonight$/);

    // Open local Web Audio ambient control and verify presets render locally.
    await page.getByRole("button", { name: /Không gian âm thanh nền/i }).click();
    await expect(page.getByRole("button", { name: "Mưa đêm" })).toBeVisible();
    await page.getByRole("button", { name: "Mưa đêm" }).click();

    // Write an Unsent Letter and verify zero draft persistence in browser storage.
    const writePage = new WritePage(page);
    await writePage.goto();
    await writePage.selectMode("Thư thất lạc");
    await writePage.selectUnsentRecipient("Gửi chính mình năm xưa");
    const draftText = "E2E_PRIVATE_DRAFT_NEVER_IN_STORAGE: Cảm ơn bản thân đã không bỏ cuộc giữa chừng.";
    await writePage.fillContent(draftText);

    const storageAudit = await page.evaluate(() => ({
      localLen: window.localStorage.length,
      sessionLen: window.sessionStorage.length,
      href: window.location.href,
    }));
    expect(storageAudit.localLen).toBe(0);
    expect(storageAudit.sessionLen).toBe(0);
    expect(storageAudit.href).not.toContain("E2E_PRIVATE_DRAFT");

    await writePage.submitUnsent();
    await expect(page.getByText(/Thư thất lạc · Gửi chính mình năm xưa/i)).toBeVisible();

    // Visit Night Sea (/bottle) -> Unsent Exchange tab renders cleanly.
    await page.goto("/bottle");
    await expect(page.getByRole("heading", { name: "Biển Đêm" })).toBeVisible();
    await expect(page.getByText("Bưu Điện Thư Thất Lạc", { exact: true })).toBeVisible();

    // Privacy check: 0 requests sent to any third-party domain!
    expect(thirdPartyUrls).toEqual([]);
  });
});
