import { useState, useEffect } from 'react';
import { Button } from './ui/button';
import type { Permission } from '../types/permissions';
import { resolveAcpPermissionRequest } from '../acp/permissionRequests';
import { defineMessages, useIntl } from '../i18n';

const i18n = defineMessages({
  allowOnce: {
    id: 'toolApprovalButtons.allowOnce',
    defaultMessage: 'Allow Once',
  },
  alwaysAllow: {
    id: 'toolApprovalButtons.alwaysAllow',
    defaultMessage: 'Always Allow',
  },
  deny: {
    id: 'toolApprovalButtons.deny',
    defaultMessage: 'Deny',
  },
  allowedOnce: {
    id: 'toolApprovalButtons.allowedOnce',
    defaultMessage: 'Allowed once',
  },
  alwaysAllowed: {
    id: 'toolApprovalButtons.alwaysAllowed',
    defaultMessage: 'Always allowed',
  },
  denied: {
    id: 'toolApprovalButtons.denied',
    defaultMessage: 'Denied',
  },
  deniedOnce: {
    id: 'toolApprovalButtons.deniedOnce',
    defaultMessage: 'Denied once',
  },
  cancelled: {
    id: 'toolApprovalButtons.cancelled',
    defaultMessage: 'Cancelled',
  },
  approvalFailed: {
    id: 'toolApprovalButtons.approvalFailed',
    defaultMessage: 'Your answer did not reach the agent. Try again.',
  },
  staleApprovalRequest: {
    id: 'toolApprovalButtons.staleApprovalRequest',
    defaultMessage: 'This approval request is no longer active.',
  },
});

const globalApprovalState = new Map<
  string,
  {
    decision: Permission | null;
    isClicked: boolean;
  }
>();

export interface ToolApprovalData {
  generation?: string;
  id: string;
  toolName: string;
  prompt?: string;
  sessionId: string;
  isClicked?: boolean;
}

export default function ToolApprovalButtons({ data }: { data: ToolApprovalData }) {
  const intl = useIntl();
  const { generation, id, toolName, prompt, sessionId, isClicked: initialIsClicked } = data;
  // The card is keyed on `generation`, so two questions about the same call stay two questions. But a
  // re-render can hand us the same call WITHOUT a generation (the adapter rebuilds the content), and looking
  // the record up under one name only is a decision the person pressed and the screen then denies ever having
  // seen. Measured on the box: after a real Allow click the card stayed mounted with decisions_found=0 and no
  // 'Allowed once' text anywhere - the click worked, the receipt did not.
  //
  // So: a component that HAS a generation reads only its generation (a second question about the same call
  // must not inherit the first one's answer), and every record is also written under `id` so a later remount
  // that lost the generation can still find what the person decided.
  const approvalStateKey = generation ?? id;
  const readStored = () => globalApprovalState.get(generation || id) ?? null;
  const writeStored = (decision: Permission | null, isClicked: boolean) => {
    if (generation) globalApprovalState.set(generation, { decision, isClicked });
    if (id) globalApprovalState.set(id, { decision, isClicked });
  };

  const storedState = readStored();
  const [decision, setDecision] = useState<Permission | null>(storedState?.decision ?? null);
  const [isClicked, setIsClicked] = useState(storedState?.isClicked ?? initialIsClicked ?? false);
  const [approvalError, setApprovalError] = useState<string | null>(null);

  const setResolvedDecision = (action: Permission) => {
    setDecision(action);
    setIsClicked(true);
    setApprovalError(null);
  };

  useEffect(() => {
    const currentState = readStored();
    if (currentState) {
      setDecision(currentState.decision);
      setIsClicked(currentState.isClicked);
    } else {
      setDecision(null);
      setIsClicked(initialIsClicked ?? false);
    }
    setApprovalError(null);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [approvalStateKey, id, generation, initialIsClicked]);

  useEffect(() => {
    writeStored(decision, isClicked);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [approvalStateKey, id, generation, decision, isClicked]);

  const handleAction = async (action: Permission) => {
    try {
      if (resolveAcpPermissionRequest(sessionId, id, generation, action)) {
        // Write the receipt BEFORE React is asked to re-render, synchronously, here. resolveAcpPermissionRequest
        // tells the session store first, and that notification can unmount THIS card in the same tick - and an
        // unmounted component never runs the effect that used to write this record. That is exactly what the
        // box showed: the seam logged 'agent answered', the card kept offering the buttons, and no decision
        // line existed anywhere in the document (decisions_found=0). A person who pressed Allow and then sees
        // the buttons again does not believe they answered, and neither can the control.
        globalApprovalState.set(generation || id, { decision: action, isClicked: true });
        if (id) globalApprovalState.set(id, { decision: action, isClicked: true });
        if (generation) globalApprovalState.set(generation, { decision: action, isClicked: true });
        setResolvedDecision(action);
      } else {
        setApprovalError(intl.formatMessage(i18n.staleApprovalRequest));
      }
    } catch (err) {
      console.error('Error confirming tool action:', err);
      // A press that blew up must SAY so on the card. Before this the only trace was a console.error nobody
      // using the team UI can open, and the person was left with a card that looks untouched after they
      // clicked it - which reads as 'the button is broken' and is the exact eternal-spinner class we agreed
      // a person must never be left in.
      const detail = err instanceof Error ? err.message : String(err);
      setApprovalError(`${intl.formatMessage(i18n.approvalFailed)} ${detail}`.slice(0, 240));
    }
  };

  if (isClicked && decision) {
    const statusMessages: Record<Permission, string> = {
      allow_once: intl.formatMessage(i18n.allowedOnce),
      always_allow: intl.formatMessage(i18n.alwaysAllowed),
      always_deny: intl.formatMessage(i18n.denied),
      deny_once: intl.formatMessage(i18n.deniedOnce),
      cancel: intl.formatMessage(i18n.cancelled),
    };
    return (
      // the recorded decision is asserted by its testid + data-decision, not by matching the English:
      // a browser control must be able to prove WHICH button was honoured even after the strings are
      // translated (this card is on all three surfaces, and 'allowed' vs 'allowed once' is not a
      // difference a person notices but it is the whole difference for Allow once vs Always allow).
      <p
        className="text-sm text-muted-foreground mt-2"
        data-testid="tool-approval-decision"
        data-decision={decision}
        data-tool={toolName}
        data-tool-call-id={id}
      >
        {toolName} - {statusMessages[decision]}
      </p>
    );
  }

  return (
    <>
      <div
        className="flex items-center gap-2 mt-2"
        data-testid="tool-approval-buttons"
        data-tool={toolName}
        data-tool-call-id={id}
      >
        <Button
          className="rounded-full"
          variant="secondary"
          data-testid="tool-approval-allow-once"
          onClick={() => handleAction('allow_once')}
        >
          {intl.formatMessage(i18n.allowOnce)}
        </Button>
        {!prompt && (
          <Button
            className="rounded-full"
            variant="secondary"
            data-testid="tool-approval-always-allow"
            onClick={() => handleAction('always_allow')}
          >
            {intl.formatMessage(i18n.alwaysAllow)}
          </Button>
        )}
        <Button
          className="rounded-full"
          variant="outline"
          data-testid="tool-approval-deny"
          onClick={() => handleAction('deny_once')}
        >
          {intl.formatMessage(i18n.deny)}
        </Button>
      </div>
      {approvalError && (
        <p className="text-sm text-red-500 mt-2" role="alert" data-testid="tool-approval-error">
          {approvalError}
        </p>
      )}
    </>
  );
}
