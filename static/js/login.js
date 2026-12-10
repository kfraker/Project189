// The landing card: Try the demo, or Sign in, which swaps the card to Google sign-in.
(function () {
    const card = document.querySelector('.login-card');
    const demoBtn = document.getElementById('try-demo-btn');
    const signInBtn = document.getElementById('show-sign-in-btn');
    const googleBtn = document.getElementById('google-btn');
    const backBtn = document.getElementById('back-btn');
    const errorBox = document.getElementById('demo-error');
    const DEMO_LABEL = demoBtn.textContent;
    const FAILED = 'Something went wrong starting the demo. Please try again.';

    function show(view) {
        card.dataset.view = view;
        (view === 'sign-in' ? googleBtn : signInBtn).focus();
    }

    const busy = () => demoBtn.getAttribute('aria-disabled') === 'true';

    signInBtn.addEventListener('click', (e) => {
        e.preventDefault(); // the link to Google is only for when this script doesn't run
        if (!busy()) show('sign-in');
    });
    backBtn.addEventListener('click', () => show('landing'));
    document.addEventListener('keydown', (e) => {
        if (e.key === 'Escape' && card.dataset.view === 'sign-in') show('landing');
    });

    // aria-disabled rather than disabled, so keyboard focus stays on the button.
    function setBusy(on) {
        demoBtn.textContent = on ? 'Setting up…' : DEMO_LABEL;
        for (const el of [demoBtn, signInBtn]) {
            if (on) el.setAttribute('aria-disabled', 'true');
            else el.removeAttribute('aria-disabled');
        }
    }

    function showError(message) {
        errorBox.textContent = message;
        errorBox.hidden = false;
    }

    // The visitor's own date, so the demo's history ends yesterday on their clock.
    function today() {
        const d = new Date();
        const pad = (n) => String(n).padStart(2, '0');
        return d.getFullYear() + '-' + pad(d.getMonth() + 1) + '-' + pad(d.getDate());
    }

    demoBtn.addEventListener('click', async () => {
        if (busy()) return;
        errorBox.hidden = true;
        setBusy(true);
        try {
            const res = await fetch('/api/demo/start?today=' + today(), {
                method: 'POST',
                headers: { 'X-Requested-With': 'fetch' },
            });
            const body = await res.json().catch(() => ({}));
            if (res.ok && body.redirect) {
                window.location.assign(body.redirect);
                return; // stays "Setting up…" until Home opens
            }
            showError(body.message || FAILED);
        } catch {
            showError(FAILED);
        }
        setBusy(false);
    });

    // Coming back with the browser's Back button can restore the page mid-setup.
    window.addEventListener('pageshow', (e) => {
        if (e.persisted) setBusy(false);
    });
})();
