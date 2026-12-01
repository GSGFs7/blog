import type { SsrIslandDefinition } from "@/types";

import Counter from "./Counter.island";

export default {
  component: Counter,
  placeholderProps: { initial: 0 },
} satisfies SsrIslandDefinition;
