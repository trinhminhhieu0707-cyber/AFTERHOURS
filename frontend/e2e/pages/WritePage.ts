import { expect, type Page } from "@playwright/test";

export class WritePage {
  constructor(readonly page: Page) {}

  async goto(): Promise<void> {
    await this.page.goto("/write");
    await expect(this.page.getByRole("heading", { name: "Viết cho đêm nay" })).toBeVisible();
  }

  async selectMode(label: string): Promise<void> {
    await this.page.getByRole("button", { name: label, exact: true }).click();
  }

  async selectUnsentRecipient(label: string): Promise<void> {
    await this.page.getByRole("button", { name: label, exact: true }).click();
  }

  async fillContent(text: string): Promise<void> {
    await this.page.locator("#write-content").fill(text);
  }

  async submitUnsent(): Promise<void> {
    await this.page.getByRole("button", { name: /Thả vào Bưu Điện Thư Thất Lạc/i }).click();
  }
}

