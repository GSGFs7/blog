import type { SsrIslandDefinition } from "@/types";

import WIP from "./WIP.island";

export default {
  component: WIP,
  placeholderProps: {
    title: "施工中",
    message: "正在努力创建新文件夹",
  },
} satisfies SsrIslandDefinition;
