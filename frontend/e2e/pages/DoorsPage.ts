import { expect, type Page } from "@playwright/test";

export class DoorsPage {
  constructor(readonly page: Page) {}

  async gotoLobby(): Promise<void> {
    await this.page.goto("/doors");
    await expect(this.page.getByRole("heading", { name: "3 Cánh Cửa Trong Bóng Tối" })).toBeVisible();
  }

  async closeAllOpenSessionsViaApi(): Promise<void> {
    await this.page.evaluate(async () => {
      const csrfPair = document.cookie
        .split(";")
        .map((s) => s.trim())
        .find((s) => s.startsWith("ah_csrf="));
      const csrf = csrfPair ? decodeURIComponent(csrfPair.split("=").slice(1).join("=")) : "";
      const res = await fetch("/api/v1/doors", { credentials: "include" });
      if (!res.ok) return;
      const data = await res.json();
      for (const s of data.sessions || []) {
        if (s.status === "waiting_match" || s.status === "active" || s.status === "completed") {
          await fetch(`/api/v1/doors/${encodeURIComponent(s.id)}/close`, {
            method: "POST",
            credentials: "include",
            headers: csrf ? { "X-CSRF-Token": csrf } : {},
          });
        }
      }
    });
  }

  async openMoodDoorCard(moodLabel: string): Promise<void> {
    await this.page.getByRole("button", { name: new RegExp(moodLabel) }).first().click();
    await expect(this.page.locator("#door-1-input")).toBeVisible();
  }

  async submitDoor1(answer: string): Promise<string> {
    await this.page.locator("#door-1-input").fill(answer);
    await this.page.getByRole("button", { name: /Gửi & (Mở khóa|Đặt trước) Cánh cửa I/i }).click();
    await this.page.waitForURL(/\/doors\/[0-9a-f-]+$/i);
    return this.page.url();
  }

  async submitActiveRound(roundNo: 2 | 3, answer: string): Promise<void> {
    await this.page.locator("textarea").first().fill(answer);
    await this.page
      .getByRole("button", { name: new RegExp(`Cánh cửa ${roundNo}`, "i") })
      .click();
  }
}

