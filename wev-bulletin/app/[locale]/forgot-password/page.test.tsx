import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, fireEvent } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { render, screen, waitFor } from '@/test-utils';
import ForgotPasswordPage from './page';
import { createClient } from '@/lib/supabase/client';

vi.mock('@/lib/supabase/client', () => ({
  createClient: vi.fn(),
}));

vi.mock('@/i18n/navigation', () => import('@/test-utils/i18n-navigation-mock'));

vi.mock('@/components/TurnstileWidget', () => import('@/test-utils/turnstile-widget-mock'));

const mockResetPasswordForEmail = vi.fn();

describe('ForgotPasswordPage', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockResetPasswordForEmail.mockResolvedValue({ error: null });
    vi.mocked(createClient).mockReturnValue({
      auth: {
        resetPasswordForEmail: mockResetPasswordForEmail,
      },
    } as never);
  });

  it('shows the shared check email state after requesting a reset link', async () => {
    const user = userEvent.setup();
    render(<ForgotPasswordPage />);

    await user.type(screen.getByPlaceholderText('you@example.com'), 'test@example.com');
    await user.click(screen.getByRole('button', { name: /complete captcha/i }));
    await user.click(screen.getByRole('button', { name: /send reset link/i }));

    await waitFor(() => {
      expect(mockResetPasswordForEmail).toHaveBeenCalledWith(
        'test@example.com',
        expect.objectContaining({
          redirectTo: expect.any(String),
          captchaToken: 'turnstile-token',
        }),
      );
    });

    expect(screen.getByRole('heading', { name: /check your email/i })).toBeVisible();
    expect(
      screen.getByText(/if an account exists for this email, we['’]ll send you a link/i),
    ).toBeVisible();
    expect(screen.getByRole('button', { name: /try again in 60s/i })).toBeDisabled();
    expect(screen.getByRole('link', { name: /log in/i })).toBeVisible();
  });

  describe('sending another link', () => {
    beforeEach(() => {
      vi.useFakeTimers();
    });

    afterEach(() => {
      vi.useRealTimers();
    });

    async function requestLinkAndWaitOutCooldown() {
      render(<ForgotPasswordPage />);
      fireEvent.change(screen.getByPlaceholderText('you@example.com'), {
        target: { value: 'test@example.com' },
      });
      fireEvent.click(screen.getByText('Complete CAPTCHA'));
      await act(async () => {
        fireEvent.click(screen.getByRole('button', { name: /send reset link/i }));
      });
      mockResetPasswordForEmail.mockClear();

      // The countdown re-arms a 1s timer each tick, so advance one tick at a time.
      for (let i = 0; i < 60; i++) {
        expect(screen.queryByRole('button', { name: /send another link/i })).toBeNull();
        await act(async () => {
          await vi.advanceTimersByTimeAsync(1_000);
        });
      }
    }

    it('sends a new CAPTCHA token, which Supabase requires for every reset email', async () => {
      await requestLinkAndWaitOutCooldown();

      // By role: a CAPTCHA hidden from the user could not be completed.
      fireEvent.click(screen.getByRole('button', { name: /complete captcha/i }));
      await act(async () => {
        fireEvent.click(screen.getByRole('button', { name: /send another link/i }));
      });

      expect(mockResetPasswordForEmail).toHaveBeenCalledTimes(1);
      expect(mockResetPasswordForEmail).toHaveBeenCalledWith(
        'test@example.com',
        expect.objectContaining({
          redirectTo: expect.stringContaining('/reset-password'),
          captchaToken: 'turnstile-token',
        }),
      );
      expect(screen.queryByText(/couldn't send another link/i)).not.toBeInTheDocument();
      expect(screen.getByRole('button', { name: /try again in 60s/i })).toBeDisabled();
    });

    it('does not reuse the token already spent on the first email', async () => {
      await requestLinkAndWaitOutCooldown();

      await act(async () => {
        fireEvent.click(screen.getByRole('button', { name: /send another link/i }));
      });

      expect(mockResetPasswordForEmail).not.toHaveBeenCalled();
      expect(screen.getByText(/couldn't send another link/i)).toBeVisible();
    });
  });
});
