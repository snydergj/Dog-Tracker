const status = document.querySelector('#status');
try {
  if (!window.isSecureContext || !('serial' in navigator)) {
    throw new Error('Open this page in desktop Chrome or Edge over HTTPS to use USB flashing.');
  }
  const response = await fetch('./release.json', { cache: 'no-store' });
  if (!response.ok) throw new Error('The firmware release is unavailable. Please retry later.');
  const release = await response.json();
  await import('https://unpkg.com/esp-web-tools@10.1.0/dist/web/install-button.js?module');
  await customElements.whenDefined('esp-web-install-button');
  for (const role of ['collar', 'base']) {
    const installer = document.getElementById(role);
    installer.manifest = `./firmware/${release.version}/${role}.json`;
    installer.querySelector('button').disabled = false;
  }
  status.textContent = `Ready to install ${release.version} from GitHub.`;
} catch (error) {
  status.textContent = error.message;
}
