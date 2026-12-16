# GitLab CI and Pi runner setup

The GitLab pipeline runs tests and deploys the protected default branch to
Camp-U24-Pi5. Both jobs use a project-specific shell runner tagged
`camp-u24-pi5`. The test job excludes `tests/test_hardware.py`, which is a
manual physical-DAQ test script; the unit suite does not require the DAQ.

## Configure the GitLab project

1. In **Settings > Repository > Branch rules**, protect `main`. Restrict pushes
   and merges to trusted maintainers.
2. In **Settings > CI/CD > Runners**, create a project runner with tag
   `camp-u24-pi5`. Lock it to this project, mark it protected, and disable
   untagged jobs.
3. Keep the runner authentication token private. Do not commit it or paste it
   into chat or shell history.

## Install GitLab Runner on Camp-U24-Pi5

Run these commands in the Pi's remote session. The package repository setup
script is downloaded for inspection before execution, following GitLab's
installation guidance:

```bash
sudo apt-get update
sudo apt-get install -y ca-certificates curl
curl --fail --location \
  "https://packages.gitlab.com/install/repositories/runner/gitlab-runner/script.deb.sh" \
  --output /tmp/gitlab-runner-repository.sh
less /tmp/gitlab-runner-repository.sh
sudo bash /tmp/gitlab-runner-repository.sh
sudo apt-get install -y gitlab-runner python3-venv
rm /tmp/gitlab-runner-repository.sh
```

In the project runner setup screen, copy the runner authentication token. Then
register interactively so the token is not embedded in a command or shell
history:

```bash
sudo gitlab-runner register
```

Enter the organization's GitLab instance URL, the project runner token, a
description such as `Camp-U24-Pi5`, the tag `camp-u24-pi5`, and select the
`shell` executor. Do not enable untagged jobs.

Use the instance's HTTPS URL if available. The existing Git remote uses HTTP;
runner tokens should not be sent over an untrusted, unencrypted connection.
Ask the GitLab administrator for the HTTPS URL if the instance has no trusted
TLS endpoint.

Enable the service and verify registration:

```bash
sudo systemctl enable --now gitlab-runner
sudo gitlab-runner verify
sudo gitlab-runner status
```

## Allow only the deployment command

The deploy job runs as the unprivileged `gitlab-runner` account. Check that the
existing deploy script is root-owned, executable, and validates the supplied
checkout path:

```bash
sudo stat -c '%U:%G %a %n' /usr/local/sbin/deploy-thermocouple-dashboard
sudo sed -n '1,240p' /usr/local/sbin/deploy-thermocouple-dashboard
```

If that script is reviewed and safe to invoke with the CI checkout path, allow
only that script through `sudo`:

```bash
sudo visudo -f /etc/sudoers.d/gitlab-runner-thermocouple-dashboard
```

Add:

```sudoers
gitlab-runner ALL=(root) NOPASSWD: /usr/local/sbin/deploy-thermocouple-dashboard *
```

Then validate the sudoers entry:

```bash
sudo visudo -c
sudo -n -l -U gitlab-runner
```

Do not grant the runner unrestricted `sudo` or add it to the Docker group. Only
trusted maintainers should be able to modify protected `main` or its CI
configuration, because the runner can deploy code to the Pi.

## Verify the first pipeline

Push to protected `main` and watch **Build > Pipelines**. The test job must pass
before the deploy job runs. Verify the deployment URL and service:

```bash
curl --fail --insecure https://10.0.20.21/
sudo systemctl status thermocouple-dashboard --no-pager
```

Keep the existing GitHub runner available until the GitLab pipeline has
successfully deployed and passed its smoke test.
