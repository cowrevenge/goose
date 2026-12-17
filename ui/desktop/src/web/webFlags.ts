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
  /**
   * Settings (see components/settings/SettingsView.tsx). Staff should still feel they are in Desktop,
   * so we keep the shell, the look and the tabs that mean something here, and remove what does not:
   *  - 'Agent' = the loop + external goosed settings of the machine this browser runs on (there isn't
   *    one; the worker lives on the sg.gs server and the Loop toggle in the composer is staff-facing),
   *  - 'App' = updates, install channel, local file/notifications - all Electron,
   *  - 'Auth' = Desktop's local OAuth accounts (ChatGPT/Claude/Codex on this machine). Kept as an empty
   *    tab, not deleted, because that is where the SSO identity will be shown once sggs Keycloak is the
   *    login - see the TODO in SettingsView.tsx.
   * 'Models' is kept but repointed: OUR profiles and their settings instead of Desktop's provider list.
   */
  hideAgentSettings: IS_WEB,
  hideAppSettings: IS_WEB,
  blankAuthSettings: IS_WEB,
  useTeamModels: IS_WEB,
  /**
   * Extensions: staff DO need this page - which tools their agent has is the whole job (shell, files,
   * memory) - so the nav item, the route and the two toggle sections stay. What a browser cannot do is
   * add an MCP server of its own: that means a command line on the machine running goose, and the
   * catalogue page is Desktop's docs site. So the two buttons go, the toggles stay.
   */
  hideExtensionCatalog: IS_WEB,
  /** The Extensions nav item / route stay visible on web even though the composer's extension picker
   *  (BottomMenuExtensionSelection) does not - a per-chat selector next to the model chip would compete
   *  with the Profiles chip, and staff set this once in Settings. */
  keepExtensionsNav: IS_WEB,
  /** Dictation (the composer mic) records on THIS machine and transcribes through a provider key held
   *  locally; live voice needs a local audio pipeline. Neither exists in a staff browser tab, so the
   *  mic is not shown at all - not greyed. */
  hideDictation: IS_WEB,
  hideVoiceSettings: IS_WEB,
  /** Desktop shows `0 / 128k` because 128000 is its fallback when no provider metadata resolves a
   *  context. Staff have no Desktop provider: the number has to come from OUR profile (the context the
   *  vLLM server was actually started with) or from the worker's own usage report. */
  contextFromProfiles: IS_WEB,
} as const;
