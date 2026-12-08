import type { Component } from "solid-js";

import type { ComponentProps } from "@/types";

// vite will generate a thin package (vite.config.mts).
// disable vite's static analysis & dynamic loading it.
export async function loadIsland(url: string): Promise<Component<ComponentProps>> {
  const { load } = await import(/* @vite-ignore */ url);
  return load();
}
