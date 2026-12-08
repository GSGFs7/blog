import type { Behavior } from "@/core/behaviors";

import { createAnnotationBehavior } from "./annotation";
import { createArticleLinkBehavior } from "./article-links";
import { createCodeExpanderBehavior } from "./code-expander";
import { createItalicEmojiBehavior } from "./italic-emoji";
import { createZoomBehavior } from "./zoom";

export function createArticleBehavior(): Behavior {
  const children: Behavior[] = [];

  return {
    mount(root, context) {
      if (children.length === 0) {
        children.push(
          createArticleLinkBehavior(),
          createCodeExpanderBehavior(),
          createZoomBehavior(),
          createItalicEmojiBehavior(),
          createAnnotationBehavior(),
        );
      }

      for (const child of children) {
        child.mount(root, context);
      }
    },
    destroy() {
      for (let i = children.length - 1; i >= 0; i--) {
        children[i].destroy?.();
      }
      children.length = 0;
    },
  };
}

export default createArticleBehavior;
