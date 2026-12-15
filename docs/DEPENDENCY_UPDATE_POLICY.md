# Dependency update policy

This policy keeps dependency maintenance reviewable and reproducible without silently changing deployed dependency versions.

## Dependabot scope

- Python (/backend), Android Gradle (/android), and GitHub Actions updates are grouped by ecosystem.
- Patch and minor updates may be grouped into reviewable pull requests.
- Semantic-version major updates are ignored by Dependabot and require an explicit maintainer-led migration review.
- Dependabot configuration changes do not themselves update any application dependency version.

## Lock files

The canonical Python inputs are:

- backend/requirements.txt
- backend/requirements-ml.txt
- backend/requirements-vision.txt

Their hash-pinned outputs are backend/requirements.lock, backend/requirements-ml.lock, and backend/requirements-vision.lock.

The manual/triggered lock refresh workflow compiles all three lock files from the corresponding input files. The pull-request lock-consistency workflow performs the same resolution and fails if any checked-in lock differs. A dependency input change must therefore include the corresponding regenerated lock file in the same change.

## Review and release rules

1. Review upstream release notes, supported Python/Gradle/Actions versions, license changes, and security advisories.
2. Run the relevant backend, Android, Worker, and secret-scan checks before merging.
3. Do not merge a major update without a compatibility plan and migration tests.
4. Do not treat a green lock check as proof that a new dependency is safe or that production has deployed it.
5. Never place credentials or private registry tokens in requirement files, lock files, or workflow logs.
