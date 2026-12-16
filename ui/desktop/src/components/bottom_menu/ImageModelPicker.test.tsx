import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { IntlTestWrapper } from '../../i18n/test-utils';
import { ImageModelPicker, isImageOff, shortImageModelName } from './ImageModelPicker';

const mockList = vi.fn();
const mockSwitch = vi.fn();
vi.mock('../../acp/imageModels', () => ({
  acpListImageModels: (...args: unknown[]) => mockList(...args),
  acpSwitchImageModel: (...args: unknown[]) => mockSwitch(...args),
}));

const MODELS = ['qwen-image-2.1-turbo-F16', 'qwen-image-2.1-turbo-Q8_0'];

describe('ImageModelPicker', () => {
  beforeEach(() => {
    mockList.mockReset();
    mockSwitch.mockReset();
  });

  it('shortens the model name to the part that differs', () => {
    expect(shortImageModelName('qwen-image-2.1-turbo-F16')).toBe('turbo-F16');
  });

  it('shows the model in use and switches when another is picked', async () => {
    mockList.mockResolvedValue({ current: MODELS[0], models: MODELS, error: null });
    mockSwitch.mockResolvedValue(undefined);
    render(<ImageModelPicker isLoading={false} />, { wrapper: IntlTestWrapper });

    const trigger = await screen.findByTestId('image-model-picker');
    expect(trigger).toHaveTextContent('turbo-F16');

    await userEvent.click(trigger);
    await userEvent.click(await screen.findByTestId(`image-model-${MODELS[1]}`));

    await waitFor(() => expect(mockSwitch).toHaveBeenCalledWith(MODELS[1]));
  });

  it('shows a red X with the reason when the switcher does not answer', async () => {
    mockList.mockResolvedValue({ current: null, models: [], error: 'did not answer' });
    render(<ImageModelPicker isLoading={false} />, { wrapper: IntlTestWrapper });
    expect(await screen.findByTestId('image-model-unavailable')).toBeInTheDocument();
    expect(screen.getByTestId('image-model-picker')).toHaveAttribute('title', 'did not answer');
  });

  it('reads the switcher spelling nothing as off', () => {
    expect(isImageOff(null)).toBe(true);
    expect(isImageOff(undefined)).toBe(true);
    expect(isImageOff('')).toBe(true);
    expect(isImageOff('off')).toBe(true);
    expect(isImageOff('Off')).toBe(true);
    expect(isImageOff(MODELS[0])).toBe(false);
  });

  it('offers Off, checked, when the image model is already off', async () => {
    // This is the shape the tray answers with: a model list and nothing in use. The tray keeps its
    // own Off menu item to itself, so goose has to add the row.
    mockList.mockResolvedValue({ current: 'off', models: MODELS, error: null });
    render(<ImageModelPicker isLoading={false} />, { wrapper: IntlTestWrapper });

    const trigger = await screen.findByTestId('image-model-picker');
    expect(trigger).toHaveTextContent('Image');

    await userEvent.click(trigger);
    const off = await screen.findByTestId('image-model-off');
    expect(off).toBeInTheDocument();
    expect(off.querySelector('svg')).toBeInTheDocument(); // the check mark
    expect(off).toHaveTextContent('Off');
    // The models are still there to turn it back on.
    expect(screen.getByTestId(`image-model-${MODELS[0]}`)).toBeInTheDocument();
  });

  it('switches the image model off through the switcher', async () => {
    mockList.mockResolvedValue({ current: MODELS[0], models: MODELS, error: null });
    mockSwitch.mockResolvedValue(undefined);
    render(<ImageModelPicker isLoading={false} />, { wrapper: IntlTestWrapper });

    await userEvent.click(await screen.findByTestId('image-model-picker'));
    await userEvent.click(await screen.findByTestId('image-model-off'));

    await waitFor(() => expect(mockSwitch).toHaveBeenCalledWith('off'));
  });

  it('does not ask the switcher twice when Off is picked while already off', async () => {
    mockList.mockResolvedValue({ current: null, models: MODELS, error: null });
    mockSwitch.mockResolvedValue(undefined);
    render(<ImageModelPicker isLoading={false} />, { wrapper: IntlTestWrapper });

    await userEvent.click(await screen.findByTestId('image-model-picker'));
    await userEvent.click(await screen.findByTestId('image-model-off'));

    expect(mockSwitch).not.toHaveBeenCalled();
  });

  it('lists Off once even if the switcher does spell it out as a model', async () => {
    mockList.mockResolvedValue({ current: MODELS[0], models: ['off', ...MODELS], error: null });
    render(<ImageModelPicker isLoading={false} />, { wrapper: IntlTestWrapper });

    await userEvent.click(await screen.findByTestId('image-model-picker'));
    await screen.findByTestId('image-model-off');
    expect(screen.getAllByText('Off')).toHaveLength(1);
  });
});
