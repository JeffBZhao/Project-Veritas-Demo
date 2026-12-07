(function () {
    'use strict';

    const KEY_STORAGE = 'openrouter_api_key';
    const VERIFIER_STORAGE = 'openrouter_code_verifier';
    const message = document.querySelector('[data-openrouter-callback-message]');
    const key = document.querySelector('[data-openrouter-callback]');

    function safeDetail(value, secrets) {
        let detail = String(value || 'Unknown error');
        secrets.forEach(function (secret) {
            if (secret) {
                detail = detail.split(secret).join('[redacted]');
            }
        });
        detail = detail.replace(/\b(?:sk-or-v1-|sk-)[A-Za-z0-9_-]{8,}\b/g, '[redacted key]');
        return detail.slice(0, 500);
    }

    function clearVerifier() {
        try {
            window.sessionStorage.removeItem(VERIFIER_STORAGE);
        } catch (error) {
            console.error(
                '[OpenRouter OAuth] Could not clear code_verifier:',
                safeDetail(error && error.message, [])
            );
        }
    }

    function fail(stage, label, detail, secrets) {
        clearVerifier();
        const safeMessage = safeDetail(detail, secrets || []);
        message.textContent = label + ': ' + safeMessage;
        console.error('[OpenRouter OAuth] ' + stage + ': ' + safeMessage);
    }

    async function exchangeCode() {
        const parameters = new URLSearchParams(window.location.search);
        const code = parameters.get('code');
        const oauthError = parameters.get('error');
        window.history.replaceState(null, '', window.location.pathname);

        if (!code) {
            fail(
                'Missing code',
                key.dataset.missingCodeMessage,
                oauthError ? 'OpenRouter returned: ' + oauthError : 'The callback URL did not include code.',
                []
            );
            return;
        }

        let verifier;
        try {
            verifier = window.sessionStorage.getItem(VERIFIER_STORAGE);
        } catch (error) {
            fail(
                'Read sessionStorage',
                key.dataset.storageFailureMessage,
                error && error.message,
                [code]
            );
            return;
        }
        if (!verifier) {
            fail(
                'Missing code_verifier in sessionStorage',
                key.dataset.missingVerifierMessage,
                'Connect again from the same browser origin and tab.',
                [code]
            );
            return;
        }

        try {
            const response = await fetch('https://openrouter.ai/api/v1/auth/keys', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    code: code,
                    code_verifier: verifier,
                    code_challenge_method: 'S256',
                }),
            });

            let data;
            try {
                data = await response.json();
            } catch (_error) {
                fail(
                    'Parse key exchange response',
                    key.dataset.exchangeFailureMessage,
                    'HTTP ' + response.status + ': Invalid JSON response.',
                    [code, verifier]
                );
                return;
            }

            const apiError = data && data.error;
            const apiMessage = typeof apiError === 'string'
                ? apiError
                : apiError && typeof apiError.message === 'string'
                    ? apiError.message
                    : '';
            const responseKey = data && typeof data.key === 'string' ? data.key : '';
            if (!response.ok) {
                fail(
                    'Exchange key',
                    key.dataset.exchangeFailureMessage,
                    'HTTP ' + response.status + (apiMessage ? ': ' + apiMessage : ''),
                    [code, verifier, responseKey]
                );
                return;
            }
            if (!data || typeof data.key !== 'string' || !data.key.trim()) {
                fail(
                    'Validate key exchange response',
                    key.dataset.exchangeFailureMessage,
                    'HTTP ' + response.status + ': Response did not include data.key.',
                    [code, verifier]
                );
                return;
            }

            try {
                window.sessionStorage.setItem(KEY_STORAGE, data.key);
                clearVerifier();
            } catch (error) {
                fail(
                    'Store key in sessionStorage',
                    key.dataset.storageFailureMessage,
                    error && error.message,
                    [code, verifier, data.key]
                );
                return;
            }

            message.textContent = key.dataset.successMessage;
            const returnUrl = new URL(key.dataset.returnUrl, window.location.origin);
            if (returnUrl.origin === window.location.origin) {
                window.setTimeout(function () {
                    window.location.replace(returnUrl.href);
                }, 1000);
            }
        } catch (error) {
            fail(
                'Exchange key',
                key.dataset.exchangeFailureMessage,
                error && error.message,
                [code, verifier]
            );
        }
    }

    document.addEventListener('DOMContentLoaded', exchangeCode);
})();
