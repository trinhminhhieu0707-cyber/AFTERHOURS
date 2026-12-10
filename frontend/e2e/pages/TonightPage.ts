import { expect, type Page } from "@playwright/test";

export class TonightPage {
  constructor(readonly page: Page) {}

  async goto(): Promise<void> {
    await this.page.goto("/tonight");
    await expect(this.page.getByText(/Những ô cửa sổ còn sáng đèn/i)).toBeVisible();
  }

  async checkinMood(moodLabel: string): Promise<void> {
    await this.page.getByRole("button", { name: moodLabel, exact: true }).click();
  }

  async openNightTicket(): Promise<void> {
    const toggle = this.page.getByRole("button", { name: /Xem & Tải Vé Đêm/i });
    if (await toggle.isVisible()) {
      await toggle.click();
    }
    await expect(this.page.getByText(/Vé Đêm AFTERHOURS/i)).toBeVisible();
  }
}

