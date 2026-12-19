document.addEventListener('DOMContentLoaded', function () {
    const provider = document.getElementById('id_provider');
    const allTypes = document.getElementById('id_all_request_types');
    const typeBoxes = Array.from(document.querySelectorAll('input[name="request_types"]'));
    function updateFields() {
        if (provider) {
            document.querySelectorAll('.lead-telegram').forEach(function (element) {
                element.hidden = provider.value !== 'telegram';
            });
            document.querySelectorAll('.lead-email').forEach(function (element) {
                element.hidden = provider.value !== 'email';
            });
        }
    }
    function updateAllTypes() {
        if (!allTypes || !typeBoxes.length) return;
        const selected = typeBoxes.filter(function (box) { return box.checked; }).length;
        allTypes.checked = selected === typeBoxes.length;
        allTypes.indeterminate = selected > 0 && selected < typeBoxes.length;
    }
    if (provider) provider.addEventListener('change', updateFields);
    const proxy = document.getElementById('lead-proxy');
    if (proxy) {
        const environment = document.getElementById('id_use_environment');
        const address = document.getElementById('lead-proxy-address');
        const edit = document.getElementById('lead-proxy-edit');
        const dialog = document.getElementById('lead-proxy-dialog');
        const check = document.getElementById('admin-proxy-check');
        const hint = document.getElementById('lead-proxy-save');
        const addressInput = document.getElementById('id_proxy_url');
        const clear = document.getElementById('id_clear_proxy');
        const fields = Array.from(dialog.querySelectorAll('input'));
        let snapshot = [];

        function updateProxy() {
            const useEnvironment = environment.checked;
            const oldAddress = useEnvironment ? proxy.dataset.environmentAddress : proxy.dataset.localAddress;
            let displayAddress = oldAddress;
            let draftChanged = useEnvironment !== (proxy.dataset.savedEnvironment === 'true');
            if (!useEnvironment) {
                draftChanged ||= fields.some((field) => field.type === 'checkbox' ? field.checked : field.value.trim());
                if (clear?.checked) {
                    displayAddress = '';
                } else if (addressInput.value.trim()) {
                    try {
                        const value = addressInput.value.trim();
                        displayAddress = new URL(value.includes('://') ? value : 'http://' + value).host;
                    } catch {
                        displayAddress = '';
                    }
                }
            }
            address.textContent = displayAddress;
            address.hidden = !displayAddress;
            edit.hidden = useEnvironment;
            document.getElementById('lead-proxy-environment').hidden = !useEnvironment;
            if (check) {
                check.hidden = draftChanged;
            }
            hint.hidden = Boolean(check && !draftChanged) || (useEnvironment && !oldAddress);
        }

        function restoreDraft() {
            fields.forEach((field, index) => {
                if (field.type === 'checkbox') {
                    field.checked = snapshot[index];
                } else {
                    field.value = snapshot[index];
                }
            });
        }

        function openDialog() {
            snapshot = fields.map((field) => field.type === 'checkbox' ? field.checked : field.value);
            dialog.showModal();
        }

        edit.addEventListener('click', openDialog);
        environment.addEventListener('change', updateProxy);
        function applyDraft() {
            dialog.close();
            updateProxy();
        }

        document.getElementById('lead-proxy-apply').addEventListener('click', applyDraft);
        dialog.addEventListener('keydown', (event) => {
            if (event.key === 'Enter' && event.target.matches('input:not([type="checkbox"])')) {
                event.preventDefault();
                applyDraft();
            }
        });
        document.getElementById('lead-proxy-cancel').addEventListener('click', () => {
            restoreDraft();
            dialog.close();
        });
        dialog.addEventListener('cancel', restoreDraft);
        if (dialog.dataset.hasErrors === 'true' && (!provider || provider.value === 'telegram')) {
            openDialog();
        }
        updateProxy();
    }
    if (allTypes) {
        allTypes.addEventListener('change', function () {
            typeBoxes.forEach(function (box) { box.checked = allTypes.checked; });
            allTypes.indeterminate = false;
        });
        if (allTypes.checked) {
            typeBoxes.forEach(function (box) { box.checked = true; });
        }
    }
    typeBoxes.forEach(function (box) { box.addEventListener('change', updateAllTypes); });
    updateAllTypes();
    updateFields();
});
