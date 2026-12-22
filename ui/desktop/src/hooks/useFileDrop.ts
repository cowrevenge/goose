import { useCallback, useState, useRef, useEffect } from 'react';
import { compressImageDataUrl, errorMessage } from '../utils/conversionUtils';
import { isTextFile, MAX_INLINE_TEXT_BYTES } from '../components/composer/attachments';
import { WEB } from '../web/webFlags';
import { uploadToBox } from '../web/webUpload';
import { defineMessages, useIntl } from '../i18n';
import { toastError } from '../toasts';

const i18n = defineMessages({
  remoteAttachmentUnsupported: {
    id: 'fileDrop.remoteAttachmentUnsupported',
    defaultMessage: 'Only images can be attached when connected to an external backend',
  },
});

export interface DroppedFile {
  id: string;
  path: string;
  name: string;
  type: string;
  isImage: boolean;
  dataUrl?: string;
  /** A text file's content, sent inline with the message (small text files only). */
  textContent?: string;
  /** Web only: read at most this many bytes and say so inside the attachment (a big log file). */
  truncateAt?: number;
  /** Web only: POST /api/attachments put this file on the box; `path` is now a real path the agent opens. */
  uploadedToBox?: boolean;
  /** Web only: that upload is in flight. Submit waits for it, or the chip would send an empty attachment. */
  uploading?: boolean;
  isLoading?: boolean;
  error?: string;
}

/**
 * Web build only (webFlags.WEB). A browser gives us the file's BYTES, never a path the server can open:
 * `window.electron.getPathForFile()` is '' in the preload shim and the goose worker runs on the sg.gs
 * box. Text-like files are already fine - FileReader puts the content in the message
 * (`<attachment name=...>body</attachment>`). The hole was everything else: a `.doc`/`.pdf`/`.zip` came
 * through as kind 'file' with an EMPTY path, so the model received `<attachment name="report.doc" />`
 * with nothing to open and the turn errored - the exact failure Shane reported. Rather than send a
 * reference to a file the server will never see, name the problem and say what to send instead.
 * Desktop is unchanged (its `GOOSE_EXTERNAL_BACKEND` path already rejects these with its own toast).
 */
const WEB_BINARY_NOTE =
  'A browser can only send the file itself. Attach text (txt, md, csv, log, json, code) or an image - ' +
  'or paste the text in.';

export const useFileDrop = () => {
  const intl = useIntl();
  const [droppedFiles, setDroppedFiles] = useState<DroppedFile[]>([]);
  const activeReadersRef = useRef<Set<FileReader>>(new Set());

  // Cleanup effect to prevent memory leaks
  useEffect(() => {
    return () => {
      // Abort any active FileReaders on unmount
      // eslint-disable-next-line react-hooks/exhaustive-deps
      const readers = activeReadersRef.current;
      readers.forEach((reader) => {
        try {
          reader.abort();
        } catch {
          // Reader might already be done, ignore errors
        }
      });
      readers.clear();
    };
  }, []);

  // Non-image attachments are sent as a client-local path, which an external
  // backend cannot open. Drop them with a notice and return the files to keep.
  const rejectUnsupportedFiles = useCallback(
    (files: File[]): File[] => {
      if (window.appConfig?.get('GOOSE_EXTERNAL_BACKEND') !== true) {
        return files;
      }
      // Our web build sets GOOSE_EXTERNAL_BACKEND (web.tsx does it from /api/web-config, measured:
      // appConfig.get('GOOSE_EXTERNAL_BACKEND') === true on http://10.0.0.93/), and this gate then threw
      // AWAY every non-image before it could be read - which is the whole 'it errors when I attach text
      // or doc' complaint, with a message no staff member would understand ('connected to an external
      // backend'). The premise is wrong for us: a browser HAS the file's bytes, so text travels inline
      // and images travel as data URLs; only a file that is neither can be sent. So on web, do not
      // blanket-reject by category - hand it to addFiles, which decides per file and says why when it
      // refuses. Desktop's real external-goosed case keeps the original behaviour untouched.
      if (WEB.attachNeedsBytes) {
        return files;
      }
      const rejected = files.filter((file) => !file.type.startsWith('image/'));
      if (rejected.length > 0) {
        toastError({
          title: intl.formatMessage(i18n.remoteAttachmentUnsupported),
          msg: rejected.map((file) => file.name).join(', '),
        });
      }
      return files.filter((file) => file.type.startsWith('image/'));
    },
    [intl]
  );

  // `sessionId` (web) is the chat this file belongs to. The BACKEND owns homes/<user>/chats/<sid>, so the
  // browser names the chat and we decide the folder - that is what makes 'files from this chat' true
  // instead of 'files this person has ever uploaded'.
  const addFiles = useCallback((files: FileList | File[], sessionId?: string) => {
    if (files.length > 0) {
      const droppedFileObjects: DroppedFile[] = [];

      for (let i = 0; i < files.length; i++) {
        const file = files[i];

        let droppedFile: DroppedFile;
        // Decided before the try so the readers below (which run outside it) can use them: with an upload
        // endpoint the bytes DO travel, so nothing is unsendable up front - the upload decides, and it
        // says why when it fails. Without that endpoint (attachUploads off) we fall back to the honest
        // refusal this file used to make unconditionally.
        const isImage0 = file.type.startsWith('image/');
        const boxUpload = WEB.attachNeedsBytes && WEB.attachUploads && !isImage0;
        // A text read is only worth starting when the file is small enough to inline. When the box is
        // keeping the file, the server hands back the head of an over-cap log instead.
        const wantTextRead =
          !isImage0 &&
          (isTextFile(file.name, file.type) || file.type.startsWith('text/')) &&
          (file.size <= MAX_INLINE_TEXT_BYTES || (WEB.attachNeedsBytes && !WEB.attachUploads));

        try {
          const path = window.electron.getPathForFile(file);
          const isImage = file.type.startsWith('image/');

          const readsText =
            !isImage && isTextFile(file.name, file.type) && file.size <= MAX_INLINE_TEXT_BYTES;

          // Web: a text file BIGGER than the inline cap is still text the user means us to read - that is
          // the job this GUI exists for (a mail/proxy log to turn into IP lists). Refusing it because it
          // is over 512 KB would be the worst kind of politeness, so we send the head and SAY so inside
          // the attachment; the model knows it is partial and the user sees the chip. A non-text file is
          // different: bytes we cannot interpret and a path the server cannot open is not an attachment,
          // it is an error, so name the problem instead.
          const webText = WEB.attachNeedsBytes && !isImage && isTextFile(file.name, file.type);
          const readsWebText = webText && file.size > MAX_INLINE_TEXT_BYTES;
          const webUnsendable =
            !boxUpload &&
            WEB.attachNeedsBytes &&
            !isImage &&
            !readsText &&
            !readsWebText &&
            !(path && path.length > 0);

          droppedFile = {
            id: `dropped-${Date.now()}-${i}-${Math.random().toString(36).slice(2, 7)}`,
            path,
            name: file.name,
            type: file.type,
            isImage,
            isLoading: !webUnsendable && (isImage || readsText || readsWebText || boxUpload),
            ...(boxUpload ? { uploading: true } : {}),
            ...(webUnsendable ? { error: WEB_BINARY_NOTE } : {}),
            ...(readsWebText ? { truncateAt: MAX_INLINE_TEXT_BYTES } : {}),
          };

          // The error lives on the item, and AttachmentRow renders it - but the hub's composer does not
          // always mount that row (measured: the chip appeared in the sentence while
          // [data-testid=attachment-row] never existed), which would make a refusal SILENT. A staff
          // member who clicks attach, picks a file and sees nothing assumes it worked. Toast it too,
          // with Desktop's own toast helper - the same one rejectUnsupportedFiles uses above.
          if (webUnsendable) {
            toastError({
              title: `${file.name}: ${WEB_BINARY_NOTE}`,
              msg: `${file.type || 'unknown type'}, ${file.size} bytes`,
            });
          }
        } catch (error) {
          console.error('Error processing file:', file.name, error);
          // Create an error file object
          droppedFile = {
            id: `dropped-error-${Date.now()}-${i}`,
            path: '',
            name: file.name,
            type: file.type,
            isImage: false,
            isLoading: false,
            error: `Failed to get file path: ${errorMessage(error, 'Unknown error')}`,
          };
        }

        droppedFileObjects.push(droppedFile);

        // Web: put the bytes ON THE BOX so the agent gets a path its own tools can open. This runs for
        // every non-image, including a text file we also send inline - the copy on disk is what lets the
        // agent read a 40 MB log in full instead of the head we pasted into the message.
        if (
          WEB.attachNeedsBytes &&
          WEB.attachUploads &&
          !droppedFile.isImage &&
          !droppedFile.error
        ) {
          const id = droppedFile.id;
          uploadToBox(file, sessionId).then((r) => {
            if (!r) return;
            setDroppedFiles((prev) =>
              prev.map((f) => {
                if (f.id !== id) return f;
                if (r.error) {
                  // it could not be stored. Whatever already travelled (inline text) stays; when nothing
                  // did, the chip carries the reason instead of an empty attachment. A size refusal is
                  // already a complete sentence the user needs, so do not decorate it with the generic note.
                  if (f.textContent != null) return { ...f, isLoading: false, uploading: false };
                  const reason = /too big/i.test(r.error)
                    ? r.error
                    : `${WEB_BINARY_NOTE} (${r.error})`;
                  return { ...f, isLoading: false, uploading: false, error: reason };
                }
                return {
                  ...f,
                  path: r.path || f.path,
                  uploadedToBox: true,
                  uploading: false,
                  isLoading: false,
                  error: undefined,
                  ...(r.kind === 'text' && f.textContent == null && r.text
                    ? {
                        textContent:
                          r.text +
                          (r.truncated
                            ? `\n\n[truncated: the first bytes of ${r.name}; the whole file is on the box at ${r.path}]`
                            : ''),
                      }
                    : {}),
                };
              })
            );
            // the panel may be open on this chat right now - tell it the folder changed
            if (!r.error) {
              try {
                window.dispatchEvent(new CustomEvent('cow:files-changed'));
              } catch {
                /* nothing listening */
              }
            }
            if (r.error) {
              toastError({ title: `${file.name}: could not upload it`, msg: r.error });
            }
          });
        }

        if (!droppedFile.isImage && droppedFile.isLoading && wantTextRead) {
          const id = droppedFile.id;
          const reader = new FileReader();
          activeReadersRef.current.add(reader);
          const done = (textContent?: string) => {
            setDroppedFiles((prev) =>
              prev.map((f) => (f.id === id ? { ...f, textContent, isLoading: false } : f))
            );
            activeReadersRef.current.delete(reader);
          };
          // a binary file with a text-like name is sent as its path, like any other file
          reader.onload = () => {
            let text = String(reader.result ?? '');
            if (text.includes('\u0000')) {
              // not text after all: on Desktop this becomes a path the agent can open; in a browser a
              // path points at nothing, so the chip carries the reason instead of an empty attachment
              done(WEB.attachNeedsBytes ? undefined : text);
              if (WEB.attachNeedsBytes && !boxUpload) {
                setDroppedFiles((prev) =>
                  prev.map((f) => (f.id === id ? { ...f, error: WEB_BINARY_NOTE } : f))
                );
                toastError({
                  title: `${file.name}: ${WEB_BINARY_NOTE}`,
                  msg: `${file.type || 'unknown type'}, ${file.size} bytes`,
                });
              }
              return;
            }
            if (droppedFile.truncateAt && text.length > droppedFile.truncateAt) {
              // say it out loud rather than let the model believe it saw the whole file
              text =
                text.slice(0, droppedFile.truncateAt) +
                `\n\n[truncated: first ${droppedFile.truncateAt} of ${file.size} bytes of ` +
                `${file.name} reached the server; the file is on the user's machine, not on this host]`;
            }
            done(text);
          };
          // an unreadable file is not an attachment either way, but only the web has no fallback path
          reader.onerror = () => {
            done(undefined);
            if (WEB.attachNeedsBytes) {
              setDroppedFiles((prev) =>
                prev.map((f) => (f.id === id ? { ...f, error: WEB_BINARY_NOTE } : f))
              );
            }
          };
          reader.onabort = () => activeReadersRef.current.delete(reader);
          // read the slice, not the whole file: a 200 MB log should not be held in memory to keep 512 KB
          reader.readAsText(droppedFile.truncateAt ? file.slice(0, droppedFile.truncateAt) : file);
        }

        if (droppedFile.isImage && !droppedFile.error) {
          const reader = new FileReader();
          activeReadersRef.current.add(reader);

          reader.onload = async (event) => {
            const dataUrl = event.target?.result as string;
            try {
              // Compress the image
              const compressedDataUrl = await compressImageDataUrl(dataUrl);
              setDroppedFiles((prev) =>
                prev.map((f) =>
                  f.id === droppedFile.id
                    ? { ...f, dataUrl: compressedDataUrl, isLoading: false }
                    : f
                )
              );
            } catch (compressionError) {
              console.error('Failed to compress image:', file.name, compressionError);
              setDroppedFiles((prev) =>
                prev.map((f) =>
                  f.id === droppedFile.id
                    ? { ...f, error: 'Failed to compress image', isLoading: false }
                    : f
                )
              );
            }
            activeReadersRef.current.delete(reader);
          };

          reader.onerror = () => {
            console.error('Failed to read image:', file.name);
            setDroppedFiles((prev) =>
              prev.map((f) =>
                f.id === droppedFile.id
                  ? { ...f, error: 'Failed to load image', isLoading: false }
                  : f
              )
            );
            activeReadersRef.current.delete(reader);
          };

          reader.onabort = () => {
            activeReadersRef.current.delete(reader);
          };

          reader.readAsDataURL(file);
        }
      }

      setDroppedFiles((prev) => [...prev, ...droppedFileObjects]);
    }
  }, []);

  const handleDrop = useCallback(
    (e: React.DragEvent<HTMLDivElement>) => {
      e.preventDefault();
      addFiles(rejectUnsupportedFiles(Array.from(e.dataTransfer.files)));
    },
    [addFiles, rejectUnsupportedFiles]
  );

  const handleDragOver = useCallback((e: React.DragEvent<HTMLDivElement>) => {
    e.preventDefault();
  }, []);

  return {
    droppedFiles,
    setDroppedFiles,
    addFiles,
    handleDrop,
    handleDragOver,
    rejectUnsupportedFiles,
  };
};
