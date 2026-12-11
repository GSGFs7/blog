import { execFileSync } from "node:child_process";
import { globSync } from "node:fs";
import { readFile } from "node:fs/promises";
import { basename, resolve } from "node:path";

import solidPlugin from "@solidjs/vite-plugin";
import tailwindcss from "@tailwindcss/vite";
import { playwright } from "@vitest/browser-playwright";
import Sonda from "sonda/vite";
import { loadEnv, type Plugin } from "vite";
import { defineConfig } from "vitest/config";

const powCrate = resolve(import.meta.dirname, "native/pow");
const powTarget = resolve(powCrate, "target");
const powWasm = resolve(powTarget, "wasm32-unknown-unknown/release/pow.wasm");

function buildCommentPow() {
  execFileSync(
    "cargo",
    [
      "build",
      "--locked",
      "--release",
      "--target",
      "wasm32-unknown-unknown",
      "--target-dir",
      powTarget,
    ],
    { cwd: powCrate, stdio: "inherit", env: { ...process.env, CARGO_ENCODED_RUSTFLAGS: "" } },
  );
}

// reload entre page when django template has updated
const djangoTemplateReload = (): Plugin => ({
  name: "django-template-reload",
  configureServer: (server) => {
    server.watcher.add([
      resolve(server.config.root, "web/templates"),
      resolve(server.config.root, "templates"),
    ]);
  },
  hotUpdate({ file, server, timestamp }) {
    if (this.environment.name !== "client" || !file.endsWith(".html")) {
      return;
    }

    // invalid TWCSS (hot update)
    const cssFile = resolve(server.config.root, "web/typescript/styles/globals.css");
    const modules = this.environment.moduleGraph.getModulesByFile(cssFile);
    const affectedModules = modules ? [...modules] : [];
    for (const module of affectedModules) {
      this.environment.moduleGraph.invalidateModule(module, undefined, timestamp, true);
    }

    this.environment.hot.send({
      type: "full-reload",
      path: "*",
    });

    return affectedModules;
  },
});

// Tailwind's plugin swallows `?raw` for CSS, and Vite still runs the CSS pipeline on any id
// ending in `.css`. Resolve `?raw` to a virtual `.mjs` module so it returns the source text.
const cssSource = (): Plugin => ({
  name: "css-source",
  enforce: "pre",
  async resolveId(source, importer) {
    const suffix = "?raw";
    if (!source.endsWith(suffix)) {
      return;
    }

    const resolved = await this.resolve(source.slice(0, -suffix.length), importer, {
      skipSelf: true,
    });
    return resolved ? `\0css-source:${resolved.id}.mjs` : undefined;
  },
  async load(id) {
    const prefix = "\0css-source:";
    if (!id.startsWith(prefix) || !id.endsWith(".mjs")) {
      return;
    }

    const file = id.slice(prefix.length, -".mjs".length);
    this.addWatchFile(file);
    return `export default ${JSON.stringify(await readFile(file, "utf8"))};`;
  },
});

interface ModuleLoaderOptions {
  pluginName: string;
  patterns: readonly string[];
  suffix: string;
  devPrefix: string;
  namePattern: string;
  virtualPrefix: string;
  chunkPrefix: string;
}

function createModuleLoaders(options: ModuleLoaderOptions): Plugin {
  const { pluginName, patterns, suffix, devPrefix, namePattern, virtualPrefix, chunkPrefix } =
    options;
  const validName = new RegExp(`^${namePattern}$`);
  const escapedPrefix = devPrefix.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const loaderUrl = new RegExp(`^${escapedPrefix}(${namePattern})\\.js$`);

  let root: string;
  let isServe = false;
  let sources = new Map<string, string>();

  const scanSources = () => {
    const discovered = new Map<string, string>();
    const files = patterns.flatMap((pattern) => globSync(pattern, { cwd: root })).sort();
    for (const file of files) {
      const name = basename(file, suffix);
      if (!validName.test(name) || discovered.has(name)) {
        throw new Error(`Invalid or duplicate ${chunkPrefix} name: ${file}`);
      }
      discovered.set(name, file);
    }
    return discovered;
  };

  return {
    name: pluginName,
    configResolved(config) {
      root = config.root;
      isServe = config.command === "serve";
      sources = scanSources();
    },
    buildStart() {
      if (this.environment.config.command !== "build") {
        return;
      }

      sources = scanSources();
      for (const name of sources.keys()) {
        this.emitFile({
          type: "chunk",
          id: virtualPrefix + name,
          name: `${chunkPrefix}-${name}`,
          preserveSignature: "strict",
        });
      }
    },
    resolveId(id) {
      const name = loaderUrl.exec(id)?.[1];
      if (name) {
        if (isServe) {
          sources = scanSources();
        }
        if (sources.has(name)) {
          return virtualPrefix + name;
        }
      }
      if (id.startsWith(virtualPrefix)) {
        return id;
      }
    },
    load(id) {
      if (id.startsWith(virtualPrefix)) {
        const file = sources.get(id.slice(virtualPrefix.length));
        if (file) {
          return `export const load = () => import(${JSON.stringify(resolve(root, file))}).then(module => module.default);`;
        }
      }
    },
  };
}

export function islandLoaders(): Plugin {
  return createModuleLoaders({
    pluginName: "island-loaders",
    patterns: ["web/typescript/islands/**/*.island.tsx", "web/typescript/features/**/*.island.tsx"],
    suffix: ".island.tsx",
    devPrefix: "/@islands/",
    namePattern: "[A-Za-z][A-Za-z0-9]*",
    virtualPrefix: "\0island-loader:",
    chunkPrefix: "island",
  });
}

export function behaviorLoaders(): Plugin {
  return createModuleLoaders({
    pluginName: "behavior-loaders",
    patterns: ["web/typescript/features/**/*.behavior.ts"],
    suffix: ".behavior.ts",
    devPrefix: "/@behaviors/",
    namePattern: "[a-z][a-z0-9-]*",
    virtualPrefix: "\0behavior-loader:",
    chunkPrefix: "behavior",
  });
}

function getPort(value: string | undefined, defaultPort: number): number {
  const port = value ? Number(value) : defaultPort;

  if (!Number.isInteger(port) || port < 1024 || port > 65535) {
    throw new Error("VITE_PORT must be a valid normal port");
  }

  return port;
}

export default defineConfig(({ command, isPreview, isSsrBuild, mode }) => {
  const vitePort = getPort(loadEnv(mode, process.cwd(), "").VITE_PORT, 5173);
  if (!isSsrBuild && !isPreview) {
    buildCommentPow();
  }
  const rolldownInputs: Record<string, string> = isSsrBuild
    ? {
        ssr: "web/typescript/ssr.tsx",
      }
    : {
        index: "web/typescript/index.tsx",
        loadTheme: "web/typescript/core/theme.ts",
        globalCss: "web/typescript/styles/globals.css",
        fontCss: "web/typescript/styles/font.css",
        markdownCss: "web/typescript/styles/markdown.css",
        // admin
        admin: "web/typescript/admin/index.ts",
      };

  return {
    base: command === "build" ? "./" : "/",
    plugins: [
      !isSsrBuild && islandLoaders(),
      !isSsrBuild && behaviorLoaders(),
      !isSsrBuild && tailwindcss(),
      solidPlugin({
        ssr: true,
        refresh: mode !== "test",
      }),
      djangoTemplateReload(),
      !isSsrBuild && cssSource(),
      !isSsrBuild &&
        process.env.ANALYZE === "1" &&
        Sonda({
          filename: "bundle-report",
          gzip: true,
          brotli: true,
          open: true,
        }),
    ],
    resolve: {
      alias: {
        "@": resolve(import.meta.dirname, "web/typescript"),
        "virtual:comment-pow": `${powWasm}?url`,
      },
      ...(mode === "test" ? { conditions: ["solid", "browser"] } : {}),
    },
    optimizeDeps: {
      // runtime-imported by the music islands, pre-bundle to avoid a dev reload on first use
      include: ["@tokenizer/http", "music-metadata"],
    },
    worker: { format: "es" },
    build: {
      outDir: isSsrBuild ? "web/static/ssr" : "web/static/dist",
      assetsDir: "",
      manifest: !isSsrBuild && "manifest.json",
      ssr: isSsrBuild,
      ssrEmitAssets: false,
      rolldownOptions: {
        input: rolldownInputs,
        output: isSsrBuild
          ? undefined // no code split in ssr mode
          : {
              codeSplitting: {
                groups: [
                  // separate the preloading helper
                  {
                    name: "preload-helper",
                    test: "\0vite/preload-helper.js",
                    priority: 1,
                  },
                  // merge small shared navigation files
                  {
                    name: "navigation-runtime",
                    test: /\/core\/navigation\/(?:contracts|runtime)\//,
                    includeDependenciesRecursively: true,
                  },
                  // merge music deps
                  {
                    name: "music-metadata-runtime",
                    test: /\/islands\/MusicPlayer\/metadata-runtime\.ts$/,
                    includeDependenciesRecursively: true,
                  },
                ],
              },
            },
      },
      cssMinify: "lightningcss",
      cssCodeSplit: true,
      minify: "oxc",
      sourcemap: process.env.ANALYZE === "1",
    },
    ssr: {
      // put the dependencies to the bundle
      noExternal: true,
    },
    server: {
      port: vitePort,
      strictPort: true,
      origin: mode === "test" ? undefined : `http://localhost:${vitePort}`,
      headers: {
        "Cross-Origin-Resource-Policy": "cross-origin",
      },
    },
    test: {
      globals: true,
      setupFiles: ["./web/typescript/test/setup.ts"],
      coverage: {
        provider: "istanbul",
        reporter: ["text", "json", "lcov"],
        include: ["web/typescript/**/*.{ts,tsx}"],
        exclude: [
          "web/typescript/**/*.test.{ts,tsx}",
          "web/typescript/**/*.d.ts",
          "web/typescript/test/**",
        ],
      },
      projects: [
        {
          extends: true,
          test: {
            name: "unit",
            environment: "jsdom",
            include: ["web/typescript/**/*.test.{ts,tsx}"],
            exclude: ["web/typescript/**/*.browser.test.{ts,tsx}"],
          },
        },
        {
          extends: true,
          test: {
            name: "browser",
            include: ["web/typescript/**/*.browser.test.{ts,tsx}"],
            browser: {
              enabled: true,
              headless: true,
              provider: playwright(),
              instances: [{ browser: "firefox" }, { browser: "chromium" }],
              trace: "retain-on-failure",
            },
          },
        },
      ],
    },
  };
});
