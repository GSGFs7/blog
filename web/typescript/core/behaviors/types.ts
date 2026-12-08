export interface BehaviorContext {
  document: Document;
  signal: AbortSignal;
}

// every behavior function must return this
export interface Behavior {
  mount(root: ParentNode, context: BehaviorContext): void;
  destroy?(): void;
}

export type BehaviorFactory = () => Behavior;

export type BehaviorModuleUrls = Readonly<Record<string, string>>;

export type BehaviorLoader = (url: string) => Promise<BehaviorFactory>;

export interface BehaviorRuntimeOptions {
  modules?: BehaviorModuleUrls;
  loadBehavior?: BehaviorLoader;
}
