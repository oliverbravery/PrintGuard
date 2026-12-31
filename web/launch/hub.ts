import { readFileSync } from "node:fs";
import { expect, test as base, type APIRequestContext, type Page } from "@playwright/test";

export type LaunchOptions = { cameraUrl: string };

export const VERSION = readFileSync(new URL("../../pyproject.toml", import.meta.url), "utf8").match(/^version = "(.+)"$/m)![1];

export const MODEL = { id: "standard-3.3", name: "Standard" };

export const launch = base.extend<LaunchOptions>({ cameraUrl: ["", { option: true }] });

export async function hubAnswers(request: APIRequestContext, version?: string): Promise<string> {
  let answered = "";
  await expect(async () => {
    const health = await (await request.get("/api/health")).json();
    expect(health).toEqual({ ok: true, version: version ?? expect.any(String) });
    answered = health.version;
  }).toPass({ timeout: 180_000 });
  return answered;
}

export async function downloadAndUse(page: Page) {
  const warning = page.getByRole("link", { name: "Choose a model" });
  await warning.click();
  await page.getByRole("group", { name: "Detection model" }).getByRole("button", { name: new RegExp(`^${MODEL.name}`) }).click();
  await page.getByRole("button", { name: /^Download \(/ }).click();
  const use = page.getByRole("button", { name: `Use ${MODEL.name}`, exact: true });
  await expect(use).toBeEnabled({ timeout: 180_000 });
  await use.click();
  await expect(page.getByRole("button", { name: "In use", exact: true })).toBeVisible({ timeout: 120_000 });
  await expect(warning).toBeHidden();
}
