/**
 * Web build flags for the Goose team GUI.
 *
 * This is the ONLY place the browser build differs in behaviour from Goose Desktop, besides the
 * transport shim (preloadShim.ts) and the model list (our profiles). Everything visual is Desktop's
 * own components, CSS and icons - staff should feel they are in Goose Desktop, so we do not
 * hand-draw a lookalike; we build ui/desktop for a browser and swap what talks to the machine.
 *
 * Set by src/web/web.tsx before the app mounts. Kept tiny and read-only at render time.
 */
const w = globalThis as unknown as { __GOOSE_WEB__?: boolean };

export const IS_WEB: boolean = w.__GOOSE_WEB__ === true;

/**
 * Things a staff member in a browser cannot use safely, or that our backend does not support:
 * anything that runs on the user's own machine (file pickers, local dirs, git worktrees) or that
 * needs Desktop-only management surfaces. We HIDE them rather than show dead buttons.
 */
export const WEB = {
  hideRecipes: IS_WEB,
  hideSkills: IS_WEB,
  hideApps: IS_WEB,
  hideScheduler: IS_WEB,
  hideExtensionManager: IS_WEB,
  hideWorkingDir: IS_WEB,
  hideGitBranch: IS_WEB,
  hideVoice: IS_WEB,
  /** Desktop's provider catalogue is meaningless for staff; our profiles replace it (WebModelChip). */
  hideModelMenu: IS_WEB,
  /** The attach button opens the local file picker (directoryChooser) - nothing to pick in a browser. */
  hideAttachments: IS_WEB,
  /** Image generation talks to the local StrataTray on the user's box - not on a staff browser. */
  imageDisabled: IS_WEB,
} as const;
