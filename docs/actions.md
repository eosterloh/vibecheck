# Why GitHub Actions has not run

See section 1 of `SETUP.md`. Short version: the workflow file is on the default branch and marked active, the run list was empty, the permissions endpoint returned 403 to the integration token, and commits were pushed by the Cursor agent. Add the workflows permission, allow Actions, set a spending limit, and start **ci** from the Actions tab with **Run workflow**.
