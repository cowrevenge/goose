/** Types for the build-time stamp helper, so tests and configs can import it under tsc. */
export declare function buildStamp(appVersion?: string): {
  app: string;
  commit: string;
  branch: string;
  builtAt: string;
  dirty: boolean;
};

export declare function buildStampDefine(appVersion?: string): string;
