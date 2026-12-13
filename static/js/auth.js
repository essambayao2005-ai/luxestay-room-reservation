/**
 * Auth pages (Login & Register) plain JavaScript:
 * - Background image preload with 1.5 s fallback before starting intro
 * - Session-once intro animation with skip on keydown/click & reduced-motion support
 * - Password show/hide toggle
 * - Submit button loading spinner (prevents double submission)
 */

(function () {
  const SESSION_KEY = 'msu_auth_intro_done';
  const PRELOAD_TIMEOUT_MS = 1500;
  const root = document.documentElement;

  function focusFirstInput() {
    const first = document.querySelector('.auth-card input:not([type="hidden"]):not([disabled])');
    if (first) {
      first.focus({ preventScroll: true });
    }
  }

  function finishIntro(skipImmediate) {
    try {
      sessionStorage.setItem(SESSION_KEY, '1');
    } catch (e) {
      // Ignore storage errors in private mode
    }
    root.classList.remove('auth-intro-pending', 'auth-intro-running');
    if (skipImmediate) {
      root.classList.add('auth-intro-quick');
    }
    document.querySelectorAll('.auth-brand, .auth-card').forEach((el) => {
      el.style.willChange = 'auto';
    });
    focusFirstInput();
  }

  function startIntro() {
    const brand = document.querySelector('.auth-brand');
    if (brand) {
      const rect = brand.getBoundingClientRect();
      const brandCenter = rect.top + rect.height / 2;
      const viewportCenter = window.innerHeight / 2;
      const shift = Math.round(viewportCenter - brandCenter);
      root.style.setProperty('--brand-shift', `${shift}px`);
    }

    root.classList.remove('auth-intro-pending');
    root.classList.add('auth-intro-running');

    // Total intro duration: fade (0.6s) + hold (0.6s) + move (0.8s) - 0.2s + card (0.7s) = ~2.5s
    const totalMs = 2550;
    const endTimer = setTimeout(() => finishIntro(false), totalMs);

    function skipOnInteract() {
      clearTimeout(endTimer);
      document.removeEventListener('keydown', skipOnInteract);
      document.removeEventListener('pointerdown', skipOnInteract);
      finishIntro(false);
    }

    document.addEventListener('keydown', skipOnInteract, { once: true });
    document.addEventListener('pointerdown', skipOnInteract, { once: true });
  }

  document.addEventListener('DOMContentLoaded', () => {
    const prefersReduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    const skipIntroAttr = root.getAttribute('data-skip-intro') === '1';
    let alreadyPlayed = false;
    try {
      alreadyPlayed = sessionStorage.getItem(SESSION_KEY) === '1';
    } catch (e) {
      alreadyPlayed = false;
    }

    if (prefersReduced || skipIntroAttr || alreadyPlayed) {
      root.classList.remove('auth-intro-pending');
      if (!prefersReduced) {
        root.classList.add('auth-intro-quick');
      }
      focusFirstInput();
    } else {
      const bgUrl = root.getAttribute('data-auth-bg');
      if (!bgUrl) {
        startIntro();
      } else {
        let started = false;
        const trigger = () => {
          if (started) return;
          started = true;
          startIntro();
        };
        const img = new Image();
        img.onload = trigger;
        img.onerror = trigger;
        img.src = bgUrl;
        setTimeout(trigger, PRELOAD_TIMEOUT_MS);
      }
    }

    // Initialize fixed @gmail.com suffix inputs
    initGmailInputs();

    // Initialize resend verification cooldown timer if present
    initResendCooldown();

    // Submit loading state: disable button & show spinner on whichever form is submitted
    document.querySelectorAll('.auth-card form').forEach((authForm) => {
      authForm.addEventListener('submit', () => {
        const submitBtn = authForm.querySelector('button[type="submit"]');
        if (submitBtn && !submitBtn.disabled) {
          const loadingText = submitBtn.getAttribute('data-loading-text') || 'Please wait...';
          submitBtn.disabled = true;
          submitBtn.innerHTML =
            `<span class="spinner-border spinner-border-sm me-2" role="status" aria-hidden="true"></span>${loadingText}`;
        }
      });
    });
  });
})();

/**
 * Manage fixed @gmail.com suffix inputs:
 * - Only username portion is editable; @gmail.com is non-editable outside the input.
 * - Prevents typing '@' or spaces.
 * - Automatically strips '@gmail.com' if user pastes a full Gmail address.
 * - Combines username + '@gmail.com' into the hidden email field on input & submit.
 */
function initGmailInputs() {
  document.querySelectorAll('[data-gmail-wrapper]').forEach((wrapper) => {
    const localInput = wrapper.querySelector('.gmail-local-input');
    const hiddenInput = wrapper.querySelector('input[type="hidden"][data-gmail-hidden]');
    if (!localInput || !hiddenInput) return;

    function normalizeLocal(raw) {
      let val = (raw || '').trim().toLowerCase();
      if (val.endsWith('@gmail.com')) {
        val = val.slice(0, -'@gmail.com'.length);
      }
      return val.replace(/\s+/g, '');
    }

    function sync() {
      const cleaned = normalizeLocal(localInput.value);
      if (localInput.value !== cleaned) {
        localInput.value = cleaned;
      }
      if (!cleaned) {
        hiddenInput.value = '';
      } else if (cleaned.includes('@')) {
        // Preserve non-gmail domain so backend rejects it explicitly
        hiddenInput.value = cleaned;
      } else {
        hiddenInput.value = `${cleaned}@gmail.com`;
      }
    }

    // Hydrate local input from initial hidden value (e.g. after validation error)
    if (hiddenInput.value && !localInput.value) {
      localInput.value = normalizeLocal(hiddenInput.value);
    }
    sync();

    localInput.addEventListener('keydown', (e) => {
      if (e.key === '@' || e.key === ' ') {
        e.preventDefault();
      }
    });

    localInput.addEventListener('paste', (e) => {
      const pasted = (e.clipboardData || window.clipboardData)?.getData('text');
      if (pasted !== undefined) {
        e.preventDefault();
        const cleaned = normalizeLocal(pasted);
        const start = localInput.selectionStart ?? localInput.value.length;
        const end = localInput.selectionEnd ?? localInput.value.length;
        localInput.value =
          localInput.value.slice(0, start) + cleaned + localInput.value.slice(end);
        const newPos = start + cleaned.length;
        localInput.setSelectionRange(newPos, newPos);
        sync();
      }
    });

    localInput.addEventListener('input', sync);
    localInput.addEventListener('blur', sync);

    const form = localInput.closest('form');
    if (form) {
      form.addEventListener('submit', sync);
    }
  });
}

/**
 * Countdown timer for the Resend Verification Code button.
 */
function initResendCooldown() {
  const btn = document.querySelector('[data-resend-cooldown]');
  if (!btn) return;
  let remaining = parseInt(btn.getAttribute('data-resend-cooldown') || '0', 10);
  if (!remaining || remaining <= 0) return;

  const baseLabel = btn.getAttribute('data-resend-label') || 'Resend Code';
  function render() {
    if (remaining > 0) {
      btn.disabled = true;
      btn.innerHTML = `<i class="bi bi-clock me-1"></i> ${baseLabel} (${remaining}s)`;
    } else {
      btn.disabled = false;
      btn.innerHTML = `<i class="bi bi-arrow-clockwise me-1"></i> ${baseLabel}`;
    }
  }
  render();

  const timer = setInterval(() => {
    remaining -= 1;
    render();
    if (remaining <= 0) {
      clearInterval(timer);
    }
  }, 1000);
}

/**
 * Toggle password visibility (used by inline onclick handlers).
 */
function togglePassword(fieldId, btn) {
  const field = document.getElementById(fieldId);
  const icon = btn ? btn.querySelector('i') : null;
  if (!field) return;
  if (field.type === 'password') {
    field.type = 'text';
    if (icon) icon.className = 'bi bi-eye-slash';
    if (btn) btn.setAttribute('aria-label', 'Hide password');
  } else {
    field.type = 'password';
    if (icon) icon.className = 'bi bi-eye';
    if (btn) btn.setAttribute('aria-label', 'Show password');
  }
}
