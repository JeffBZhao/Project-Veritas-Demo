(function () {
    'use strict';

    document.addEventListener('submit', function (event) {
        const form = event.target;
        if (!(form instanceof HTMLFormElement) || form.method.toLowerCase() !== 'post') {
            return;
        }
        const apiKey = window.sessionStorage.getItem('openrouter_api_key');
        if (!apiKey) {
            return;
        }

        event.preventDefault();
        const submitter = event.submitter;
        const formData = new FormData(form);
        if (submitter && submitter.name) {
            formData.append(submitter.name, submitter.value);
        }
        const headers = { 'X-User-OpenRouter-Key': apiKey };
        headers['X-User-OpenRouter-Model'] =
            window.sessionStorage.getItem('openrouter_model') || 'openai/gpt-4o';

        fetch(form.action || window.location.href, {
            method: 'POST',
            headers: headers,
            body: formData,
            credentials: 'same-origin',
        }).then(async function (response) {
            if (response.redirected) {
                window.location.assign(response.url);
                return;
            }
            const html = await response.text();
            document.open();
            document.write(html);
            document.close();
        }).catch(function () {
            const errorMessage = document.querySelector('[data-openrouter-form-error]');
            window.alert(errorMessage.dataset.message);
        });
    });
})();
