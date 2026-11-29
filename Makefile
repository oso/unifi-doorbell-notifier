NAME    := unifi-doorbell-notifier
VERSION := $(shell sed -n 's/^__version__ = "\(.*\)"/\1/p' src/unifi_doorbell_notifier/__init__.py)
TARBALL := $(NAME)-$(VERSION).tar.gz
DISTDIR := $(CURDIR)/dist

DEBIAN_IMAGE ?= debian:trixie
GIT_REMOTE   ?= origin
TAG          := v$(VERSION)

.PHONY: all set-version check-version tarball arch deb deb-docker \
	release-check release clean

all: arch

# Propagate the version from __init__.py to the packaging files and the man
# page. `make set-version VERSION=x.y.z` also rewrites __init__.py first.
# A new debian/changelog entry is added only if the top one differs.
set-version:
	@test -n "$(VERSION)" || { echo "no version found" >&2; exit 1; }
	sed -i 's/^__version__ = ".*"/__version__ = "$(VERSION)"/' \
		src/unifi_doorbell_notifier/__init__.py
	sed -i -e 's/^pkgver=.*/pkgver=$(VERSION)/' \
		-e "$$(grep -q '^pkgver=$(VERSION)$$' packaging/arch/PKGBUILD || \
			echo 's/^pkgrel=.*/pkgrel=1/')" packaging/arch/PKGBUILD
	sed -i '1s/^\.TH \([^ ]* [^ ]*\) [^ ]* "$(NAME) [^"]*"/.TH \1 $(shell date +%F) "$(NAME) $(VERSION)"/' \
		man/$(NAME).1
	@if ! head -1 debian/changelog | grep -q '($(VERSION))'; then \
		name=$${DEBFULLNAME:-$$(git config user.name)}; \
		email=$${DEBEMAIL:-$$(git config user.email)}; \
		{ printf '%s (%s) unstable; urgency=medium\n\n' $(NAME) $(VERSION); \
		  printf '  * New upstream release.\n\n'; \
		  printf ' -- %s <%s>  %s\n\n' "$$name" "$$email" "$$(date -R)"; \
		  cat debian/changelog; } > debian/changelog.new; \
		mv debian/changelog.new debian/changelog; \
		echo "debian/changelog: added $(VERSION) entry, edit it as needed"; \
	fi

# The package versions must match the Python package version.
check-version:
	@arch_ver=$$(sed -n 's/^pkgver=//p' packaging/arch/PKGBUILD); \
	deb_ver=$$(sed -n '1s/.*(\([^)-]*\).*).*/\1/p' debian/changelog); \
	man_ver=$$(sed -n '1s/^\.TH .*"$(NAME) \([^"]*\)".*/\1/p' man/$(NAME).1); \
	if [ "$$arch_ver" != "$(VERSION)" ] || [ "$$deb_ver" != "$(VERSION)" ] || \
	   [ "$$man_ver" != "$(VERSION)" ]; then \
		echo "version mismatch: python=$(VERSION) PKGBUILD=$$arch_ver debian=$$deb_ver man=$$man_ver" >&2; \
		exit 1; \
	fi

# Source tarball of the committed tree (uncommitted changes are not included).
tarball: check-version
	@mkdir -p $(DISTDIR)
	git archive --format=tar.gz --prefix=$(NAME)-$(VERSION)/ \
		-o $(DISTDIR)/$(TARBALL) HEAD

arch: tarball
	cp $(DISTDIR)/$(TARBALL) packaging/arch/
	cd packaging/arch && PKGDEST=$(DISTDIR) makepkg -f --cleanbuild

# On a Debian/Ubuntu host with build-essential and the Build-Depends.
deb: check-version
	dpkg-buildpackage -us -uc -b
	@mkdir -p $(DISTDIR)
	mv ../$(NAME)_$(VERSION)_* $(DISTDIR)/

# From any host with docker: builds the committed tree in $(DEBIAN_IMAGE).
deb-docker: tarball
	docker run --rm -v $(DISTDIR):/out $(DEBIAN_IMAGE) sh -euc '\
		apt-get update -qq; \
		apt-get install -qq -y --no-install-recommends build-essential \
			debhelper dh-python pybuild-plugin-pyproject python3-all \
			python3-hatchling >/dev/null; \
		cd /tmp; tar xzf /out/$(TARBALL); cd $(NAME)-$(VERSION); \
		dpkg-buildpackage -us -uc -b; \
		cp ../$(NAME)_$(VERSION)_* /out/; \
		chown $(shell id -u):$(shell id -g) /out/*'

# The release is built from HEAD, so the tree must be clean and the tag new.
release-check: check-version
	@git diff --quiet HEAD && test -z "$$(git ls-files --others --exclude-standard)" || \
		{ echo "working tree is not clean" >&2; exit 1; }
	@! git rev-parse -q --verify refs/tags/$(TAG) >/dev/null || \
		{ echo "tag $(TAG) already exists" >&2; exit 1; }
	@git remote get-url $(GIT_REMOTE) >/dev/null
	@git ls-remote --exit-code --tags $(GIT_REMOTE) $(TAG) >/dev/null; \
	case $$? in \
	0) echo "tag $(TAG) already exists on $(GIT_REMOTE)" >&2; exit 1;; \
	2) ;; \
	*) echo "cannot reach $(GIT_REMOTE)" >&2; exit 1;; \
	esac
	@command -v gh >/dev/null || { echo "gh is not installed" >&2; exit 1; }

# Build all packages, tag HEAD, push the tag and create the GitHub release
# with the top debian/changelog entry as release notes.
release: release-check
	$(MAKE) arch deb-docker
	git tag -a $(TAG) -m "$(NAME) $(VERSION)"
	git push $(GIT_REMOTE) $(TAG)
	sed -n '3,/^ -- /{/^ -- /d;p}' debian/changelog | sed '$${/^$$/d}' \
		> $(DISTDIR)/release-notes.md
	gh release create $(TAG) --verify-tag --title "$(NAME) $(VERSION)" \
		--notes-file $(DISTDIR)/release-notes.md \
		$(DISTDIR)/$(TARBALL) \
		$(DISTDIR)/$(NAME)-$(VERSION)-*-any.pkg.tar.zst \
		$(DISTDIR)/$(NAME)_$(VERSION)_all.deb

clean:
	rm -rf $(DISTDIR) build .pybuild
	rm -rf packaging/arch/src packaging/arch/pkg packaging/arch/*.tar.gz
	rm -rf debian/.debhelper debian/$(NAME) debian/files debian/*.substvars \
		debian/*.debhelper.log debian/debhelper-build-stamp
