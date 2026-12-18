# Playwright and the Chromium build that matches it come with the base image.
# The tag pins Python and Playwright together; change both on purpose, not by drift.
FROM apify/actor-python-playwright:3.13-1.66.0

# The unprivileged user the image provides. Playwright starts Chromium without
# Chromium's own sandbox, so not running as root is the containment there is.
USER myuser

# Dependencies first, so a source-only change does not reinstall them.
COPY --chown=myuser:myuser requirements.txt ./
RUN python --version \
 && pip install --no-cache-dir -r requirements.txt \
 && pip freeze

COPY --chown=myuser:myuser . ./

# Fail the build, not the first run, on a syntax error.
RUN python -m compileall -q src/

CMD ["python", "src/main.py"]
