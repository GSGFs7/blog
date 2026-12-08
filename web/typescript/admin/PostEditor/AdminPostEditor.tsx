import { createEffect, createSignal, onSettled } from "solid-js";

import type { IslandModuleUrls } from "@/types";

const { bootstrap, cleanup } = await import("@/core/islands/bootstrap");

type MarkdownPreview = { html: string; island_modules: IslandModuleUrls };
const emptyPreview: MarkdownPreview = { html: "", island_modules: {} };

export function AdminPostEditor(props: Readonly<{ textarea: HTMLTextAreaElement }>) {
  let previewContainerRef: HTMLDivElement | undefined;
  let renderRequestId = 0;
  const katexCssUrl = props.textarea.dataset.katexCssUrl || "/static/katex/katex.min.css";
  const markdownCssUrl = props.textarea.dataset.markdownCssUrl || "";
  const tailwindCssUrl = props.textarea.dataset.tailwindCssUrl || "";

  const [source, setSource] = createSignal(props.textarea.value);
  const [debouncedSource, setDebouncedSource] = createSignal(props.textarea.value);
  const [preview, setPreview] = createSignal(emptyPreview);
  const [isDark, setIsDark] = createSignal(true);

  // debounc 300ms
  createEffect(
    () => source(),
    (val) => {
      const timer = setTimeout(() => setDebouncedSource(val), 300);
      return () => clearTimeout(timer);
    },
  );

  // render markdown
  createEffect(
    () => debouncedSource(),
    (markdownRaw) => {
      const requestId = ++renderRequestId;
      if (!markdownRaw) {
        setPreview(emptyPreview);
        return;
      }

      const controller = new AbortController();
      const timeoutId = setTimeout(() => controller.abort(), 10_000);

      const markdownBody = markdownRaw.replace(/^---\s*\n[\s\S]*?\n---\s*\n/, "");
      void (async () => {
        try {
          const res = await fetch("/api/markdown/render", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ markdown: markdownBody }),
            signal: controller.signal,
          });
          if (!res.ok) {
            throw new Error(`Markdown render failed: ${res.status}`);
          }

          const data = (await res.json()) as MarkdownPreview;
          // avoid covered by old data
          if (requestId === renderRequestId) {
            setPreview(data);
          }
        } catch (e) {
          if (e instanceof DOMException && e.name === "AbortError") {
            return;
          }
          if (requestId === renderRequestId) {
            console.error(e);
          }
        }
      })();

      return () => {
        clearTimeout(timeoutId);
        controller.abort();
      };
    },
  );

  // sync solid & hidden textarea state
  createEffect(
    () => source(),
    (val: string) => {
      props.textarea.value = val;
    },
  );

  // prevent css pollution, use shadow DOM
  createEffect(
    () => ({ dark: isDark(), preview: preview() }),
    ({ dark, preview }) => {
      if (!previewContainerRef) {
        return;
      }

      let shadow = previewContainerRef.shadowRoot;
      if (!shadow) {
        // do not merge with HTML content update
        shadow = previewContainerRef.attachShadow({ mode: "open" });
        shadow.innerHTML = `
          <link rel="stylesheet" href="${tailwindCssUrl}" />
          <link rel="stylesheet" href="${markdownCssUrl}" />
          <link rel="stylesheet" href="${katexCssUrl}" />
          <div id="content-container"></div>
        `;
      }

      // update content
      const container = shadow.getElementById("content-container");
      if (!container) {
        return;
      }

      cleanup(container);
      container.className = dark ? "dark" : "";
      container.innerHTML = `
        <div class="markdown-body is-decorated">
          ${preview.html}
        </div>
      `;
      bootstrap(container, preview.island_modules);
      return () => cleanup(container);
    },
  );

  // inject katex CSS into global head for `@font-face` support inside shadow DOM
  onSettled(() => {
    if (!document.head.querySelector(`link[href="${katexCssUrl}"]`)) {
      const link = document.createElement("link");
      link.rel = "stylesheet";
      link.href = katexCssUrl;
      document.head.appendChild(link);
    }
  });

  const handleInput = (e: InputEvent & { currentTarget: HTMLTextAreaElement; target: Element }) => {
    setSource(e.currentTarget.value);
  };

  const handleKeyDown = (e: KeyboardEvent & { currentTarget: HTMLTextAreaElement }) => {
    if ((e.ctrlKey || e.metaKey) && e.key === "s") {
      e.preventDefault();
      const form = props.textarea.closest("form");
      form?.submit();
    }
  };

  return (
    <div
      style={{
        "--font-sans": '"LXGW WenKai", sans-serif',
        "--font-mono": '"Maple Mono Normal", monospace',
        display: "flex",
        "flex-wrap": "wrap",
        gap: "1rem",
        width: "100%",
      }}
    >
      {/* left. input area */}
      <textarea
        style={{
          flex: "1 1 32rem",
          height: "max(50vh, 600px)",
          padding: "1rem",
          border: "1px solid",
          "border-color": isDark() ? "#444c56" : "#d1d5db",
          "border-radius": "0.5rem",
          resize: "none",
          outline: "none",
          // it not a bug, mono font only in editor
          "font-family": "var(--font-mono)",
          "box-sizing": "border-box",
          "background-color": isDark() ? "#0d1117" : "#ffffff",
          color: isDark() ? "#e6edf3" : "#000000",
          "min-width": "min(100%, 32rem)",
          "font-size": "18px",
        }}
        value={source()}
        onInput={handleInput}
        onKeyDown={handleKeyDown}
      ></textarea>

      {/* right. preview area */}
      <div
        style={{
          flex: "1 1 32rem",
          height: "max(50vh, 600px)",
          padding: "1rem",
          border: "1px solid #d1d5db",
          "border-radius": "0.5rem",
          "overflow-y": "auto",
          "background-color": isDark() ? "#1a1c25" : "#f8fafc",
          "box-sizing": "border-box",
          position: "relative",
          "min-width": "min(100%, 32rem)",
        }}
      >
        <button
          onClick={(e) => {
            e.preventDefault();
            setIsDark(!isDark());
          }}
          style={{
            position: "absolute",
            top: "0.5rem",
            right: "0.5rem",
            padding: "0.25rem 0.5rem",
            cursor: "pointer",
            "border-radius": "0.25rem",
            border: "1px solid",
            "border-color": isDark() ? "#444c56" : "#d1d5db",
            background: isDark() ? "#24292f" : "#ffffff",
            color: isDark() ? "#e6edf3" : "#24292f",
            "font-size": "0.8rem",
            "z-index": 10,
          }}
        >
          {isDark() ? "Light Mode" : "Dark Mode"}
        </button>
        <div ref={(el) => (previewContainerRef = el)}></div>
      </div>
    </div>
  );
}
