import { createArticleLinkBehavior } from "./implementations/article-links";
import { createBlogHeaderBehavior } from "./implementations/blog-header";
import { createImagePlaceholderBehavior } from "./implementations/image-placeholder";
import { createMobileDecorationBehavior } from "./implementations/mobile-decoration";
import { createNavbarAvatarBehavior } from "./implementations/navbar-avatar";
import type { BehaviorDefinition } from "./types";

function articleBehavior(name: keyof typeof import("./article")) {
  return async () => (await import("./article"))[name];
}

export const behaviorRegistry = [
  {
    selector: ".site-navbar__avatar-link",
    inline: createNavbarAvatarBehavior,
  },
  {
    selector: "[data-blog-header]",
    inline: createBlogHeaderBehavior,
  },
  {
    selector: ".markdown-body pre, .markdown-body .terminal",
    load: articleBehavior("createCodeExpanderBehavior"),
  },
  {
    selector: "[data-mobile-undecorated]",
    inline: createMobileDecorationBehavior,
  },
  {
    selector: "img.image-placeholder",
    inline: createImagePlaceholderBehavior,
  },
  {
    selector: ".markdown-body img",
    load: articleBehavior("createZoomBehavior"),
  },
  {
    selector: ".markdown-body a[href]",
    inline: createArticleLinkBehavior,
  },
  {
    selector: ".markdown-body em, .markdown-body i",
    load: articleBehavior("createItalicEmojiBehavior"),
  },
  {
    selector: ".markdown-body [data-note]",
    load: articleBehavior("createAnnotationBehavior"),
  },
  {
    selector: "[data-click-swap]",
    load: async () => (await import("./implementations/click-swap")).createClickSwapBehavior,
  },
] satisfies readonly BehaviorDefinition[];
