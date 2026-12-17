import { Check, ImageIcon, LoaderCircle, X } from 'lucide-react';
import { useCallback, useEffect, useState } from 'react';
import { acpListImageModels, acpSwitchImageModel } from '../../acp/imageModels';
import { defineMessages, useIntl } from '../../i18n';
import { WEB } from '../../web/webFlags';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '../ui/dropdown-menu';
import { Tooltip, TooltipContent, TooltipTrigger } from '../ui/Tooltip';

const i18n = defineMessages({
  image: { id: 'imageModelPicker.image', defaultMessage: 'Image' },
  imageModel: { id: 'imageModelPicker.imageModel', defaultMessage: 'Image model' },
  switching: { id: 'imageModelPicker.switching', defaultMessage: 'Switching…' },
  restartHint: {
    id: 'imageModelPicker.restartHint',
    defaultMessage: 'Switching restarts the model server.',
  },
  failed: { id: 'imageModelPicker.failed', defaultMessage: 'Could not switch the image model' },
  unavailable: {
    id: 'imageModelPicker.unavailable',
    defaultMessage: 'StrataTray did not answer with image models',
  },
  noModels: { id: 'imageModelPicker.noModels', defaultMessage: 'No image models found' },
  off: { id: 'imageModelPicker.off', defaultMessage: 'Off' },
  // The web build never uploads images: image generation runs against the local StrataTray on a
  // staff member's own machine, which a browser tab does not have. Show the chip (Desktop's layout)
  // but keep it inert, and say why.
  disabledByAdmin: {
    id: 'imageModelPicker.disabledByAdmin',
    defaultMessage: 'Disabled by admin',
  },
});

/// The tray's own "Image: Off" entry. `GET /image` does not list it (its `models` array is the gguf
/// files), so without this the picker could turn the image model ON but never back off - the tray menu
/// was the only way. `POST /image {"model":"off"}` is what the tray does for its own Off item.
const IMAGE_OFF = 'off';

/** Is this the "image is off" state, however the switcher spells it? */
export function isImageOff(current: string | null | undefined): boolean {
  return !current || current.trim().toLowerCase() === IMAGE_OFF;
}

/** "qwen-image-2.1-turbo-F16" -> "turbo-F16": the part that differs between the models. */
export function shortImageModelName(name: string): string {
  return name.replace(/^qwen-image-[\d.]+-/i, '');
}

interface ImageModelPickerProps {
  isLoading: boolean;
}

/**
 * The image model picker in the chat bar, next to the thinking picker. It switches through the
 * same switcher as the tray's Image menu, so both agree. The agent never switches it.
 * A red X when the switcher did not answer (or offered no image model); opening it asks again.
 */
export function ImageModelPicker({ isLoading }: ImageModelPickerProps) {
  const intl = useIntl();
  const [current, setCurrent] = useState<string | null>(null);
  const [models, setModels] = useState<string[]>([]);
  const [switching, setSwitching] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  // Why the switcher could not give a list; null once it has answered.
  const [unavailable, setUnavailable] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    if (WEB.imageDisabled) {
      // No round trip: the local image server is not reachable from a staff browser by design.
      setCurrent(IMAGE_OFF);
      setModels([]);
      setUnavailable(null);
      setError(null);
      return;
    }
    try {
      const list = await acpListImageModels();
      if (list.error) {
        setModels([]);
        setCurrent(null);
        setUnavailable(list.error);
        return;
      }
      setCurrent(list.current);
      setModels(list.models);
      setUnavailable(list.models.length === 0 ? intl.formatMessage(i18n.noModels) : null);
    } catch (e) {
      setModels([]);
      setUnavailable(
        e instanceof Error && e.message ? e.message : intl.formatMessage(i18n.unavailable)
      );
    }
  }, [intl]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  // The agent can switch too (image_model, generate_image's model), so look again after each turn.
  useEffect(() => {
    if (!isLoading) void refresh();
  }, [isLoading, refresh]);

  const pick = async (model: string) => {
    if (switching) return;
    if (model === current || (isImageOff(model) && isImageOff(current))) return;
    setSwitching(model);
    setError(null);
    try {
      await acpSwitchImageModel(model);
      setCurrent(model);
    } catch (e) {
      setError(e instanceof Error && e.message ? e.message : intl.formatMessage(i18n.failed));
    } finally {
      setSwitching(null);
      void refresh();
    }
  };

  const label = switching
    ? intl.formatMessage(i18n.switching)
    : isImageOff(current)
      ? intl.formatMessage(i18n.image)
      : shortImageModelName(current as string);

  if (WEB.imageDisabled) {
    // Same chip, same classes, same place in the bar as Desktop - inert and greyed. It says just 'Off'
    // (what it IS); the reason is a hover tooltip, because a permanent 'Disabled by admin' next to every
    // control is what makes a tool look broken rather than configured.
    return (
      <Tooltip>
        <TooltipTrigger asChild>
          <span
            data-testid="image-model-picker"
            data-disabled-by-admin="true"
            aria-disabled="true"
            className="flex items-center text-text-primary/35 cursor-not-allowed select-none"
          >
            <ImageIcon className="mr-1 h-4 w-4 flex-shrink-0" />
            <span className="text-xs">{intl.formatMessage(i18n.off)}</span>
          </span>
        </TooltipTrigger>
        <TooltipContent side="top">
          <p>{intl.formatMessage(i18n.disabledByAdmin)}</p>
        </TooltipContent>
      </Tooltip>
    );
  }

  return (
    <DropdownMenu onOpenChange={(open) => open && void refresh()}>
      <DropdownMenuTrigger
        data-testid="image-model-picker"
        className="flex items-center hover:cursor-pointer text-text-primary/70 hover:text-text-primary transition-colors"
        title={unavailable ?? error ?? intl.formatMessage(i18n.imageModel)}
      >
        {switching ? (
          <LoaderCircle className="mr-1 h-4 w-4 flex-shrink-0 animate-spin" />
        ) : (
          <ImageIcon className="mr-1 h-4 w-4 flex-shrink-0" />
        )}
        {unavailable && !switching ? (
          <X data-testid="image-model-unavailable" className="h-4 w-4 flex-shrink-0 text-red-500" />
        ) : (
          <span className={error ? 'text-xs text-red-500' : 'text-xs'}>{label}</span>
        )}
      </DropdownMenuTrigger>
      <DropdownMenuContent side="top" align="center" className="w-64 text-sm">
        <h6 className="text-xs text-text-primary mt-2 ml-2">
          {intl.formatMessage(i18n.imageModel)}
        </h6>
        {/* The tray's Off, which GET /image never lists. First, like the tray's own menu, and checked
            whenever nothing is on - so goose can turn the image model off without the tray. */}
        <DropdownMenuItem
          data-testid="image-model-off"
          disabled={switching !== null}
          onSelect={() => void pick(IMAGE_OFF)}
        >
          <span className="truncate">{intl.formatMessage(i18n.off)}</span>
          {isImageOff(current) && <Check className="ml-auto h-4 w-4" />}
        </DropdownMenuItem>
        {models
          .filter((model) => !isImageOff(model))
          .map((model) => (
            <DropdownMenuItem
              key={model}
              data-testid={`image-model-${model}`}
              disabled={switching !== null}
              onSelect={() => void pick(model)}
            >
              <span className="truncate">{model}</span>
              {model === current && <Check className="ml-auto h-4 w-4" />}
            </DropdownMenuItem>
          ))}
        {unavailable ? (
          <p className="px-2 pb-2 pt-1 text-xs text-red-500">
            {intl.formatMessage(i18n.unavailable)}: {unavailable}
          </p>
        ) : (
          <p className="px-2 pb-2 pt-1 text-xs text-text-secondary">
            {error ?? intl.formatMessage(i18n.restartHint)}
          </p>
        )}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
