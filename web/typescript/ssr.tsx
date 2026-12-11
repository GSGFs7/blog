// compile this file with ssr mode.

import { NoHydration, renderToString } from "@solidjs/web";

import type { ComponentProps, SsrIslandDefinition } from "@/types";

const definitions = import.meta.glob<SsrIslandDefinition>(
  ["./islands/**/*.ssr.ts", "./features/**/*.ssr.ts"],
  {
    eager: true,
    import: "default",
  },
);

export function buildSsrManifest() {
  const islands: Record<string, { props: ComponentProps; html: string }> = Object.create(null);
  const staticIslands: Record<string, string> = Object.create(null);

  for (const [file, definition] of Object.entries(definitions)) {
    const name = file.slice(file.lastIndexOf("/") + 1, -".ssr.ts".length);
    if (name in islands || name in staticIslands) {
      throw new Error(`Duplicate SSR island name: ${file}`);
    }

    const Component = definition.component;
    const props = definition.placeholderProps ?? {};
    if (definition.static) {
      staticIslands[name] = renderToString(() => (
        // some component may be handled incorrectly by markdown sanitize.
        // for this reason, disable hydration for them.
        <NoHydration>
          <Component {...props} />
        </NoHydration>
      ));
    } else {
      islands[name] = { props, html: renderToString(() => <Component {...props} />) };
    }
  }

  return { islands, staticIslands };
}

export { generateHydrationScript } from "@solidjs/web";
