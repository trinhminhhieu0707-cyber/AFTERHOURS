import fs from "node:fs";
import { expect, test } from "@playwright/test";
import { LoginPage } from "./pages/LoginPage";
import { TonightPage } from "./pages/TonightPage";

test.describe("E2E-04: Mobile Viewport (390x844), PWA Manifest & Night Ticket PNG download", () => {
  test.use({ viewport: { width: 390, height: 844 } });

  test("serves valid PWA manifest & icon, fits mobile viewport cleanly, and exports Night Ticket PNG", async ({
    page,
  }) => {
    // 1. Verify PWA manifest & local SVG app icon.
    const manifestRes = await page.request.get("/manifest.webmanifest");
    expect(manifestRes.status()).toBe(200);
    const manifest = await manifestRes.json();
    expect(manifest.display).toBe("standalone");
    expect(manifest.start_url).toBe("/tonight");

    const iconRes = await page.request.get("/icon.svg");
    expect(iconRes.status()).toBe(200);

    // 2. Demo login on iPhone 14 viewport (390x844).
    const loginPage = new LoginPage(page);
    await loginPage.goto();
    await loginPage.clickDemoLogin();
    await page.waitForURL(/\/tonight$/);

    const tonight = new TonightPage(page);
    await expect(page.getByText(/Những ô cửa sổ còn sáng đèn/i)).toBeVisible();

    // 3. Verify 5-tab mobile bottom nav is visible and there is zero horizontal overflow.
    const mobileNav = page.getByRole("navigation", { name: "Điều hướng di động" });
    await expect(mobileNav).toBeVisible();
    for (const label of ["Đêm nay", "Viết", "Biển Đêm", "Hộp thư", "Bài của tôi"]) {
      await expect(mobileNav.getByRole("link", { name: label })).toBeVisible();
    }

    const overflowCheck = await page.evaluate(() => ({
      scrollWidth: document.documentElement.scrollWidth,
      innerWidth: window.innerWidth,
    }));
    expect(overflowCheck.scrollWidth).toBeLessThanOrEqual(overflowCheck.innerWidth);

    // 4. Check in mood, open Night Ticket, and verify real PNG file download from local Canvas.
    await tonight.checkinMood("Mất ngủ");
    await tonight.openNightTicket();

    const downloadPromise = page.waitForEvent("download");
    await page.getByRole("button", { name: /Tải ảnh Vé Đêm/i }).click();
    const download = await downloadPromise;
    expect(download.suggestedFilename()).toMatch(/^afterhours-ve-dem-.*\.png$/);

    const filePath = await download.path();
    expect(filePath).toBeTruthy();
    if (filePath) {
      const stat = fs.statSync(filePath);
      expect(stat.size).toBeGreaterThan(10_000); // Non-empty real 1080x1920 PNG
    }
  });
});

