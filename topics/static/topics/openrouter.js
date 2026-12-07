(function () {
    'use strict';

    const KEY_STORAGE = 'openrouter_api_key';
    const VERIFIER_STORAGE = 'openrouter_code_verifier';
    const VERIFIER_PATTERN = /^[A-Za-z0-9._~-]{43,128}$/;
    const CHALLENGE_PATTERN = /^[A-Za-z0-9_-]{43}$/;

    function toBase64Url(bytes) {
        let binary = '';
        bytes.forEach(function (byte) {
            binary += String.fromCharCode(byte);
        });
        return btoa(binary).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
    }

    function renderControls() {
        document.querySelectorAll('.openrouter-controls').forEach(function (controls) {
            const connected = Boolean(window.sessionStorage.getItem(KEY_STORAGE));
            controls.querySelector('[data-openrouter-status]').textContent = connected
                ? controls.dataset.connectedLabel
                : controls.dataset.disconnectedLabel;
            controls.querySelector('[data-openrouter-connect]').hidden = connected;
            controls.querySelector('[data-openrouter-disconnect]').hidden = !connected;
        });
        window.dispatchEvent(new Event('openrouter-connection-change'));
    }

    document.addEventListener('DOMContentLoaded', function () {
        renderControls();

        document.querySelectorAll('[data-openrouter-connect]').forEach(function (button) {
            button.addEventListener('click', async function () {
                const controls = button.closest('.openrouter-controls');
                try {
                    const random = new Uint8Array(32);
                    crypto.getRandomValues(random);
                    const verifier = toBase64Url(random);
                    if (!VERIFIER_PATTERN.test(verifier)) {
                        throw new Error('Generated code_verifier did not meet PKCE requirements');
                    }
                    const digest = await crypto.subtle.digest(
                        'SHA-256',
                        new TextEncoder().encode(verifier)
                    );
                    const challenge = toBase64Url(new Uint8Array(digest));
                    if (!CHALLENGE_PATTERN.test(challenge)) {
                        throw new Error('Generated code_challenge did not meet PKCE requirements');
                    }

                    const callbackUrl = new URL(controls.dataset.callbackUrl, window.location.origin);
                    if (callbackUrl.origin !== window.location.origin || !callbackUrl.pathname.endsWith('/')) {
                        throw new Error('Callback URL must use this origin and end with a slash');
                    }

                    window.sessionStorage.setItem(VERIFIER_STORAGE, verifier);

                    const authorizationUrl = new URL('https://openrouter.ai/auth');
                    authorizationUrl.searchParams.set('callback_url', callbackUrl.href);
                    authorizationUrl.searchParams.set('code_challenge', challenge);
                    authorizationUrl.searchParams.set('code_challenge_method', 'S256');
                    window.location.assign(authorizationUrl.href);
                } catch (error) {
                    controls.querySelector('[data-openrouter-status]').textContent = controls.dataset.errorLabel;
                    console.error(
                        '[OpenRouter OAuth] PKCE initialization failed:',
                        error && error.message ? error.message : 'Unknown error'
                    );
                }
            });
        });

        document.querySelectorAll('[data-openrouter-disconnect]').forEach(function (button) {
            button.addEventListener('click', function () {
                window.sessionStorage.removeItem(KEY_STORAGE);
                window.sessionStorage.removeItem(VERIFIER_STORAGE);
                window.sessionStorage.removeItem('openrouter_model');
                renderControls();
            });
        });
    });
})();
