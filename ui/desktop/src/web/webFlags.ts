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
  /**
   * Web: ONE __gooseWebSend starts ONE chat. The seam dispatches Desktop's own SESSION_CREATED +
   * ADD_ACTIVE_SESSION (which carries initialMessage, so the mounted chat submits it) and then navigates to
   * the pair view. App.tsx's PairRouteWrapper creates a session when the route state has an initialMessage
   * and NO resumeSessionId - and it reads that name from the URL query, not from history.state. The old code
   * set it only in history.state, so the route created a SECOND chat running the same prompt: measured on the
   * box as two chats, two session/request_permission frames for one command, and a card answered in a chat
   * the control was not grading. Turning this off restores the old bare '#/pair' hash.
   */
  singleChatOnSend: true,
  /**
   * Attachments: STAFF NEED THIS and a browser can do it honestly. This was hidden on the theory that a
   * file picker is a machine-local surface; it isn't - `ChatInput` uses a plain `<input type=file>` and
   * `useFileDrop` reads the chosen bytes with FileReader, so the file's CONTENT travels in the message
   * and no local path is involved. What does not travel is a path, so the binary case is handled in
   * useFileDrop behind WEB (a `.doc`/`.pdf` cannot be opened by a server that never saw the disk - the
   * old code attached `path: ''` and the turn failed with an unhelpful error, which is what Shane hit).
   * Images already work (dataUrl). See webFlags notes in useFileDrop.
   */
  hideAttachments: false,
  /** True when the agent runs somewhere this browser cannot hand a PATH to (our box, not a local
   *  goosed). useFileDrop uses it to refuse a file whose bytes it cannot inline - see that file. */
  attachNeedsBytes: IS_WEB,
  /**
   * Web: POST the attached file to our backend (/api/attachments) so it lands UNDER THE USER'S HOME on
   * this box and the agent can open it by path. Without this a browser attachment is either inlined text
   * or nothing at all - and 'nothing at all' is what made attach useless (the model saw
   * `<attachment name="clean.txt" />` with no bytes behind it and said so). Turning this off returns the
   * old bytes-only behaviour, which is why the arms that prove the upload assert the path exists.
   */
  attachUploads: IS_WEB,
  /** Web: refuse an over-cap pick BEFORE the browser base64s it, using the number the server published
   *  (/api/web-config maxUploadMb) so the message and the rule are one number. He asked for this
   *  explicitly: 'create upload limits.. lets say 25MB.. and tell user file is too big!' */
  attachSizeGuard: IS_WEB,
  /** Web: delete Desktop's 'goose' watermark. It is an <a href="https://goose-docs.ai"> absolutely
   *  positioned at top-right with z-[60], so in the browser it both (a) sends staff to the goose website
   *  from the middle of a work chat and (b) sits on top of the Chat-files button we just put at right-4
   *  top-3 - which is what Shane objected to ('this "goose" logo points to goose website and is in the way
   *  of stuff. simply find and delete it', 2026-12-18). Desktop keeps its branding; this is the one place
   *  the web build removes a piece of Desktop's chrome outright. */
  hideWatermark: IS_WEB,
  /** Web: the Team (admin) drawer on the LEFT of the chat - all users, their chats, and a read-only
   *  look at any one of them, with counts. Item 6 (Shane, 2026-12-18): 'build admin panel on the left
   *  side of admin that shows all users, and clicking users shows session/chat names lilst, and can
   *  open that session. with stats of sorts'. The button renders only when /whoami says the VERIFIED
   *  token carried goose-admins, and the three routes it calls refuse anybody else server-side; this
   *  flag is the on/off, the role is the gate. */
  adminPanel: IS_WEB,
  /** Web: also drop Desktop's titlebar DRAG STRIP (App.tsx renders `div.titlebar-drag-region`, which
   *  main.css pins at top:0, height:32px, width:100%, z-index:50). Its job is to let you drag an Electron
   *  frameless window by its top edge; a browser has no such window, but the div still spanned the whole
   *  top of the chat and swallowed clicks - the control proved it by calling elementFromPoint at the
   *  Chat-files button's own centre and getting THAT div back. Same complaint, second offender:
   *  'in the way of stuff'. Desktop keeps its draggable titlebar. */
  hideTitlebarDrag: IS_WEB,
  /** Web: the chat's files in a right-hand panel opened from the header (Claude's artifacts shape), listing
   *  ONLY this chat's folder. It replaced a strip above the composer that listed every file the user had
   *  ever uploaded - 'Files from this chat (12)' in a chat with one file (Shane, 2026-12-18). */
  filePanel: IS_WEB,
  /** Web: deleting a chat must also delete it SERVER-side (our record, the chat folder, and goose's stored
   *  session). Measured: ACP session/delete was answered OK and the chat came back on reload. */
  serverSideDelete: IS_WEB,
  /** Image GENERATION is a different feature (it talks to the local StrataTray on the user's box), so
   *  the Image chip stays off while the attach button is on. Attaching a picture still works: it comes
   *  in as bytes through the same file input. */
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
   * Settings > Memories. The memory files live in OUR homes tree on the box and the
   * caps are the backend's numbers, so the page that edits them belongs to the web surface;
   * Desktop's memories are local to that machine. Staff need to SEE what is sent with every
   * message, or a stale memory is unsolvable.
   */
  memoriesPanel: IS_WEB,
  /**
   * Extensions: staff DO need this page - which tools their agent has is the whole job (shell, files,
   * memory) - so the nav item, the route and the two toggle sections stay. What a browser cannot do is
   * add an MCP server of its own: that means a command line on the machine running goose, and the
   * catalogue page is Desktop's docs site. So the two buttons go, the toggles stay.
   */
  hideExtensionCatalog: IS_WEB,
  /**
   * ONE list, not 'Default Extensions' over 'Available Extensions'. Desktop splits by enabled and sorts
   * each half, so flipping a switch MOVES the card to the other section - staff lose their place, and
   * Shane's instruction was explicit: put them all in the same place, do not move them around, and let
   * the toggle be the on/off. The order here is the order the server returned (builtin first, then
   * bundled, then alphabetical - ExtensionsSection's own sort), and it does not depend on enabled, so a
   * card sits still when you switch it. The switch itself is unchanged: it still writes `enabled`.
   */
  singleExtensionList: IS_WEB,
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
