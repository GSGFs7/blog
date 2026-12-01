import type { Component as SolidComponent } from "solid-js";

export type ComponentProps = Record<string, unknown>;
export type IslandModuleUrls = Readonly<Record<string, string>>;
export type SsrIslandDefinition = {
  component: SolidComponent<ComponentProps>;
  placeholderProps?: ComponentProps;
  static?: true;
};
