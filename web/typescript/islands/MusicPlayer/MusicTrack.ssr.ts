import type { SsrIslandDefinition } from "@/types";

import MusicTrack from "./MusicTrack.island";

export default {
  component: MusicTrack,
  static: true,
} satisfies SsrIslandDefinition;
