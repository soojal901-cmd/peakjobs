(() => {
  'use strict';

  const STORAGE_KEYS = {
    JOBS: 'peakjobs_roles_v1',
    THEME: 'peakjobs_theme_v1',
    ALERTS: 'peakjobs_alerts_v1',
  };

  /**
   * Safe localStorage wrapper so private browsing or restricted origins never throw.
   */
  const storage = {
    get(key, fallback) {
      try {
        const raw = window.localStorage.getItem(key);
        return raw ? JSON.parse(raw) : fallback;
      } catch {
        return fallback;
      }
    },
    set(key, value) {
      try {
        window.localStorage.setItem(key, JSON.stringify(value));
      } catch {
        // Ignore storage quota or security errors silently
      }
    },
  };

  // Start strictly with zero jobs unless the user explicitly publishes one
  const initialStoredJobs = storage.get(STORAGE_KEYS.JOBS, []);
  const state = {
    jobs: Array.isArray(initialStoredJobs) ? initialStoredJobs : [],
    search: '',
    category: 'all',
    workplace: 'all',
    activeJobId: null,
  };

  const els = {
    html: document.documentElement,
    themeToggle: document.getElementById('themeToggle'),
    searchInput: document.getElementById('searchInput'),
    categoryButtons: Array.from(document.querySelectorAll('.filter-pill[data-category]')),
    workplaceFilter: document.getElementById('workplaceFilter'),
    roleCount: document.getElementById('roleCount'),
    clearAllJobsBtn: document.getElementById('clearAllJobsBtn'),
    jobList: document.getElementById('jobList'),
    emptyState: document.getElementById('emptyState'),
    emptyTitle: document.getElementById('emptyTitle'),
    emptyDesc: document.getElementById('emptyDesc'),
    emptyPostBtn: document.getElementById('emptyPostBtn'),
    resetFiltersBtn: document.getElementById('resetFiltersBtn'),
    emptyAlertLink: document.getElementById('emptyAlertLink'),
    openPostModalBtn: document.getElementById('openPostModalBtn'),
    postModal: document.getElementById('postModal'),
    closePostModalBtn: document.getElementById('closePostModalBtn'),
    cancelPostModalBtn: document.getElementById('cancelPostModalBtn'),
    postJobForm: document.getElementById('postJobForm'),
    postFormError: document.getElementById('postFormError'),
    detailModal: document.getElementById('detailModal'),
    closeDetailModalBtn: document.getElementById('closeDetailModalBtn'),
    detailMetaTop: document.getElementById('detailMetaTop'),
    detailTitle: document.getElementById('detailTitle'),
    detailTags: document.getElementById('detailTags'),
    detailDescription: document.getElementById('detailDescription'),
    detailApplyLink: document.getElementById('detailApplyLink'),
    deleteRoleBtn: document.getElementById('deleteRoleBtn'),
    alertForm: document.getElementById('alertForm'),
    alertEmail: document.getElementById('alertEmail'),
    alertFeedback: document.getElementById('alertFeedback'),
    currentYear: document.getElementById('currentYear'),
  };

  function initTheme() {
    const savedTheme = storage.get(STORAGE_KEYS.THEME, null);
    if (savedTheme === 'dark' || savedTheme === 'light') {
      els.html.setAttribute('data-theme', savedTheme);
      return;
    }
    const prefersDark =
      typeof window.matchMedia === 'function' &&
      window.matchMedia('(prefers-color-scheme: dark)').matches;
    els.html.setAttribute('data-theme', prefersDark ? 'dark' : 'light');
  }

  function toggleTheme() {
    const current = els.html.getAttribute('data-theme') === 'dark' ? 'dark' : 'light';
    const next = current === 'dark' ? 'light' : 'dark';
    els.html.setAttribute('data-theme', next);
    storage.set(STORAGE_KEYS.THEME, next);
  }

  function isValidEmail(value) {
    return /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(value);
  }

  function normalizeApplyHref(rawInput) {
    const trimmed = rawInput.trim();
    if (!trimmed) return null;

    if (isValidEmail(trimmed)) {
      return `mailto:${trimmed}`;
    }

    const withProtocol = /^https?:\/\//i.test(trimmed) ? trimmed : `https://${trimmed}`;
    try {
      const parsed = new URL(withProtocol);
      if (parsed.protocol === 'http:' || parsed.protocol === 'https:') {
        return parsed.href;
      }
      return null;
    } catch {
      return null;
    }
  }

  function formatRelativeDate(timestamp) {
    if (!timestamp) return 'Just now';
    const diffMs = Math.max(0, Date.now() - Number(timestamp));
    const minutes = Math.floor(diffMs / 60000);
    if (minutes < 1) return 'Just now';
    if (minutes < 60) return `${minutes}m ago`;
    const hours = Math.floor(minutes / 60);
    if (hours < 24) return `${hours}h ago`;
    const days = Math.floor(hours / 24);
    return `${days}d ago`;
  }

  function hasActiveFilters() {
    return (
      state.search.trim().length > 0 ||
      state.category !== 'all' ||
      state.workplace !== 'all'
    );
  }

  function getFilteredJobs() {
    const query = state.search.trim().toLowerCase();
    return state.jobs.filter((job) => {
      if (state.category !== 'all' && job.category !== state.category) {
        return false;
      }
      if (state.workplace !== 'all' && job.workplace !== state.workplace) {
        return false;
      }
      if (query) {
        const haystack = [job.title, job.company, job.location, job.category, job.workplace]
          .join(' ')
          .toLowerCase();
        if (!haystack.includes(query)) {
          return false;
        }
      }
      return true;
    });
  }

  function createTag(text, isMono = false) {
    const span = document.createElement('span');
    span.className = isMono ? 'tag tag-mono' : 'tag';
    span.textContent = text;
    return span;
  }

  function render() {
    const filtered = getFilteredJobs();
    const totalCount = state.jobs.length;
    const shownCount = filtered.length;

    els.roleCount.textContent = shownCount === 1 ? '1 role' : `${shownCount} roles`;
    els.clearAllJobsBtn.classList.toggle('hidden', totalCount === 0);

    els.jobList.replaceChildren();

    if (shownCount === 0) {
      els.emptyState.classList.remove('hidden');

      if (totalCount > 0 && hasActiveFilters()) {
        els.emptyTitle.textContent = 'No matching roles';
        els.emptyDesc.textContent = 'No open positions match your current search or filter selection.';
        els.resetFiltersBtn.classList.remove('hidden');
        els.emptyPostBtn.classList.add('hidden');
        els.emptyAlertLink.classList.add('hidden');
      } else {
        els.emptyTitle.textContent = 'No roles listed yet';
        els.emptyDesc.textContent =
          'PEAKJOBS currently has zero active job listings. Check back soon or publish a role to open the board.';
        els.resetFiltersBtn.classList.add('hidden');
        els.emptyPostBtn.classList.remove('hidden');
        els.emptyAlertLink.classList.remove('hidden');
      }
      return;
    }

    els.emptyState.classList.add('hidden');

    const fragment = document.createDocumentFragment();
    filtered.forEach((job) => {
      const card = document.createElement('button');
      card.type = 'button';
      card.className = 'job-card';
      card.addEventListener('click', () => openDetailModal(job.id));

      const main = document.createElement('div');
      main.className = 'job-card-main';

      const company = document.createElement('div');
      company.className = 'job-card-company';
      company.textContent = `${job.company} · ${formatRelativeDate(job.createdAt)}`;

      const title = document.createElement('h3');
      title.className = 'job-card-title';
      title.textContent = job.title;

      main.append(company, title);

      const meta = document.createElement('div');
      meta.className = 'job-card-meta';
      meta.append(
        createTag(job.category),
        createTag(job.workplace),
        createTag(job.location)
      );
      if (job.compensation) {
        meta.append(createTag(job.compensation, true));
      }

      card.append(main, meta);
      fragment.append(card);
    });

    els.jobList.append(fragment);
  }

  function openModal(modalEl, focusTarget) {
    modalEl.classList.remove('hidden');
    document.body.style.overflow = 'hidden';
    if (focusTarget) {
      window.requestAnimationFrame(() => focusTarget.focus());
    }
  }

  function closeModal(modalEl) {
    modalEl.classList.add('hidden');
    const anyOpen =
      !els.postModal.classList.contains('hidden') ||
      !els.detailModal.classList.contains('hidden');
    if (!anyOpen) {
      document.body.style.overflow = '';
    }
  }

  function openPostModal() {
    els.postFormError.textContent = '';
    openModal(els.postModal, document.getElementById('jobTitle'));
  }

  function closePostModal() {
    closeModal(els.postModal);
  }

  function openDetailModal(jobId) {
    const job = state.jobs.find((item) => item.id === jobId);
    if (!job) return;

    state.activeJobId = job.id;
    els.detailMetaTop.textContent = `${job.company} · Posted ${formatRelativeDate(job.createdAt)}`;
    els.detailTitle.textContent = job.title;

    els.detailTags.replaceChildren(
      createTag(job.category),
      createTag(job.workplace),
      createTag(job.location)
    );
    if (job.compensation) {
      els.detailTags.append(createTag(job.compensation, true));
    }

    els.detailDescription.textContent = job.description;
    els.detailApplyLink.href = job.applyHref;
    openModal(els.detailModal, els.closeDetailModalBtn);
  }

  function closeDetailModal() {
    state.activeJobId = null;
    closeModal(els.detailModal);
  }

  function handlePostJobSubmit(event) {
    event.preventDefault();
    els.postFormError.textContent = '';

    const formData = new FormData(els.postJobForm);
    const title = String(formData.get('title') || '').trim();
    const company = String(formData.get('company') || '').trim();
    const category = String(formData.get('category') || '').trim();
    const workplace = String(formData.get('workplace') || '').trim();
    const location = String(formData.get('location') || '').trim();
    const compensation = String(formData.get('compensation') || '').trim();
    const applyRaw = String(formData.get('applyUrl') || '').trim();
    const description = String(formData.get('description') || '').trim();

    if (!title || !company || !location || !applyRaw || !description) {
      els.postFormError.textContent = 'Please complete all required fields.';
      return;
    }

    const applyHref = normalizeApplyHref(applyRaw);
    if (!applyHref) {
      els.postFormError.textContent = 'Please enter a valid application URL (https://...) or email address.';
      return;
    }

    const newJob = {
      id: `job_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`,
      title,
      company,
      category,
      workplace,
      location,
      compensation,
      applyHref,
      description,
      createdAt: Date.now(),
    };

    state.jobs.unshift(newJob);
    storage.set(STORAGE_KEYS.JOBS, state.jobs);

    els.postJobForm.reset();
    closePostModal();
    render();
  }

  function handleDeleteActiveRole() {
    if (!state.activeJobId) return;
    state.jobs = state.jobs.filter((job) => job.id !== state.activeJobId);
    storage.set(STORAGE_KEYS.JOBS, state.jobs);
    closeDetailModal();
    render();
  }

  function handleClearAllJobs() {
    state.jobs = [];
    storage.set(STORAGE_KEYS.JOBS, state.jobs);
    render();
  }

  function handleResetFilters() {
    state.search = '';
    state.category = 'all';
    state.workplace = 'all';
    els.searchInput.value = '';
    els.workplaceFilter.value = 'all';
    els.categoryButtons.forEach((btn) => {
      btn.classList.toggle('is-active', btn.dataset.category === 'all');
    });
    render();
  }

  function handleAlertSubmit(event) {
    event.preventDefault();
    const email = els.alertEmail.value.trim();

    if (!isValidEmail(email)) {
      els.alertFeedback.classList.add('is-error');
      els.alertFeedback.textContent = 'Please enter a valid email address.';
      return;
    }

    const subscribers = storage.get(STORAGE_KEYS.ALERTS, []);
    const list = Array.isArray(subscribers) ? subscribers : [];
    if (!list.includes(email.toLowerCase())) {
      list.push(email.toLowerCase());
      storage.set(STORAGE_KEYS.ALERTS, list);
    }

    els.alertFeedback.classList.remove('is-error');
    els.alertFeedback.textContent = 'Subscribed. We will notify you when new roles are published.';
    els.alertForm.reset();
  }

  function bindEvents() {
    els.themeToggle.addEventListener('click', toggleTheme);

    els.searchInput.addEventListener('input', (event) => {
      state.search = event.target.value;
      render();
    });

    els.categoryButtons.forEach((btn) => {
      btn.addEventListener('click', () => {
        state.category = btn.dataset.category || 'all';
        els.categoryButtons.forEach((item) => item.classList.toggle('is-active', item === btn));
        render();
      });
    });

    els.workplaceFilter.addEventListener('change', (event) => {
      state.workplace = event.target.value;
      render();
    });

    els.resetFiltersBtn.addEventListener('click', handleResetFilters);
    els.clearAllJobsBtn.addEventListener('click', handleClearAllJobs);

    els.openPostModalBtn.addEventListener('click', openPostModal);
    els.emptyPostBtn.addEventListener('click', openPostModal);
    els.closePostModalBtn.addEventListener('click', closePostModal);
    els.cancelPostModalBtn.addEventListener('click', closePostModal);
    els.postJobForm.addEventListener('submit', handlePostJobSubmit);

    els.closeDetailModalBtn.addEventListener('click', closeDetailModal);
    els.deleteRoleBtn.addEventListener('click', handleDeleteActiveRole);

    els.postModal.addEventListener('click', (event) => {
      if (event.target === els.postModal) closePostModal();
    });
    els.detailModal.addEventListener('click', (event) => {
      if (event.target === els.detailModal) closeDetailModal();
    });

    document.addEventListener('keydown', (event) => {
      if (event.key === 'Escape') {
        if (!els.postModal.classList.contains('hidden')) closePostModal();
        if (!els.detailModal.classList.contains('hidden')) closeDetailModal();
      }
    });

    els.alertForm.addEventListener('submit', handleAlertSubmit);
  }

  function init() {
    if (els.currentYear) {
      els.currentYear.textContent = String(new Date().getFullYear());
    }
    initTheme();
    bindEvents();
    render();
  }

  init();
})();
