import type { BehaviorFactory } from "./types";

export async function loadBehavior(url: string): Promise<BehaviorFactory> {
  const { load } = await import(/* @vite-ignore */ url);
  return load();
}
