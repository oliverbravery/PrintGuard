import { readFileSync } from "node:fs";
import { expect, test as base, type APIRequestContext } from "@playwright/test";

export type LaunchOptions = { cameraUrl: string };

export const VERSION = readFileSync(new URL("../../pyproject.toml", import.meta.url), "utf8").match(/^version = "(.+)"$/m)![1];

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
