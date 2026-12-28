(function () {
  const themeButtons = document.querySelectorAll('[data-theme-toggle]');
  const applyTheme = (theme) => {
    const isDark = theme === 'dark';
    document.documentElement.dataset.theme = isDark ? 'dark' : 'light';
    themeButtons.forEach((button) => {
      const label = isDark ? 'Beralih ke tema terang' : 'Beralih ke tema gelap';
      button.setAttribute('aria-pressed', String(isDark));
      button.setAttribute('aria-label', label);
      button.title = label;
      const text = button.querySelector('[data-theme-label]');
      if (text) text.textContent = isDark ? 'Tema terang' : 'Tema gelap';
      button.querySelectorAll('[data-theme-icon]').forEach((icon) => {
        icon.hidden = icon.dataset.themeIcon !== (isDark ? 'dark' : 'light');
      });
    });
  };
  applyTheme(localStorage.getItem('siraja-theme') === 'dark' ? 'dark' : 'light');
  themeButtons.forEach((button) => {
    button.addEventListener('click', () => {
      const nextTheme = document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark';
      localStorage.setItem('siraja-theme', nextTheme);
      applyTheme(nextTheme);
    });
  });

  const today = document.getElementById('today');
  const todayLabel = document.getElementById('today-label');
  if (today && todayLabel) {
    const now = new Date();
    const month = String(now.getMonth() + 1).padStart(2, '0');
    const day = String(now.getDate()).padStart(2, '0');
    today.dateTime = `${now.getFullYear()}-${month}-${day}`;
    todayLabel.textContent = new Intl.DateTimeFormat('id-ID', {
      weekday: 'long',
      day: '2-digit',
      month: 'short',
      year: 'numeric',
    }).format(now);
  }

  document.querySelectorAll('[data-digits-only]').forEach((input) => {
    input.addEventListener('input', () => {
      input.value = input.value.replace(/[^0-9]/g, '').slice(0, input.maxLength);
    });
  });

  document.querySelectorAll('[data-password-toggle]').forEach((button) => {
    const passwordInput = document.getElementById(button.dataset.passwordToggle);
    if (!passwordInput) return;
    const openEye = button.querySelectorAll('[data-eye-open]');
    const closedEye = button.querySelectorAll('[data-eye-closed]');
    const updateVisibility = (isVisible) => {
      passwordInput.type = isVisible ? 'text' : 'password';
      button.setAttribute('aria-pressed', String(isVisible));
      button.setAttribute(
        'aria-label',
        isVisible ? 'Sembunyikan kata sandi' : 'Tampilkan kata sandi',
      );
      openEye.forEach((iconPart) => { iconPart.hidden = !isVisible; });
      closedEye.forEach((iconPart) => { iconPart.hidden = isVisible; });
    };
    updateVisibility(passwordInput.type === 'text');
    button.addEventListener('pointerdown', (event) => {
      if (event.isPrimary && event.button === 0) event.preventDefault();
    });
    button.addEventListener('click', (event) => {
      const showPassword = passwordInput.type === 'password';
      updateVisibility(showPassword);
      if (event.detail === 0) passwordInput.focus({ preventScroll: true });
    });
  });

  const caraBayar = document.querySelector('[name="cara_bayar"]');
  const bpjsField = document.querySelector('[name="bpjs"]');
  if (caraBayar && bpjsField) {
    const wrapper = bpjsField.closest('label');
    const requiredMarker = wrapper.querySelector('[data-bpjs-required]');
    const sinkronBPJS = () => {
      const aktif = caraBayar.value === 'BPJS';
      wrapper.classList.toggle('hidden', !aktif);
      bpjsField.required = aktif;
      if (requiredMarker) requiredMarker.hidden = !aktif;
    };
    caraBayar.addEventListener('change', sinkronBPJS);
    sinkronBPJS();
  }

  const loincCatalogSelect = document.getElementById('loinc-catalog-select');
  if (loincCatalogSelect) {
    const loincFields = {
      kategori: document.getElementById('loinc-kategori'),
      spesimen: document.getElementById('loinc-spesimen'),
      metode: document.getElementById('loinc-metode'),
      satuan: document.getElementById('loinc-satuan'),
      rujukan: document.getElementById('loinc-rujukan'),
    };
    const syncLoincFields = () => {
      const selected = loincCatalogSelect.options[loincCatalogSelect.selectedIndex];
      loincFields.kategori.value = selected?.dataset.kategori || '';
      loincFields.spesimen.value = selected?.dataset.spesimen || '';
      loincFields.metode.value = selected?.dataset.metode || '';
      loincFields.satuan.value = selected?.dataset.satuan || '';
      loincFields.rujukan.value = selected?.dataset.rujukan || '';
    };
    loincCatalogSelect.addEventListener('change', syncLoincFields);
    syncLoincFields();
  }

  const toggleRequiredFields = (selectName, groupSelector, requiredValues) => {
    const select = document.querySelector(`[name="${selectName}"]`);
    const group = document.querySelector(groupSelector);
    if (!select || !group) return;
    const sync = () => {
      const required = requiredValues.includes(select.value);
      group.hidden = !required;
      group.querySelectorAll('input, textarea').forEach((field) => {
        field.required = required;
      });
    };
    select.addEventListener('change', sync);
    sync();
  };
  toggleRequiredFields('allergy_type', '[data-allergy-details-group]', [
    'drug', 'food', 'other',
  ]);
  toggleRequiredFields('disease_history_status', '[data-disease-history-fields]', [
    'yes',
  ]);

  const nurseExamForm = document.querySelector('[data-nurse-exam-form]');
  if (nurseExamForm) {
    const nurseSections = Array.from(
      nurseExamForm.querySelectorAll('[data-nurse-section]'),
    );
    const nurseSectionByName = new Map(
      nurseSections.map((section) => [section.dataset.nurseSection, section]),
    );
    const sectionCompletion = (section) => {
      const requiredFields = Array.from(
        section.querySelectorAll('input, select, textarea'),
      ).filter((field) => (
        field.required
        && !field.disabled
        && !field.closest('[hidden]')
      ));
      const completed = requiredFields.filter((field) => field.validity.valid).length;
      return {
        complete: requiredFields.length > 0 && completed === requiredFields.length,
        completed,
        total: requiredFields.length,
      };
    };
    const updateNurseTriageSummary = () => {
      const value = (name) => nurseExamForm.elements.namedItem(name)?.value.trim() || '';
      const subjective = value('subjektif');
      const physicalExam = value('objektif_fisik');
      const systolic = value('tekanan_sistolik');
      const diastolic = value('tekanan_diastolik');
      const temperature = value('suhu');
      const weight = value('berat');
      const height = value('tinggi');
      const smoking = value('merokok');
      const objective = [];
      if (systolic && diastolic) objective.push(`Tekanan darah ${systolic}/${diastolic} mmHg`);
      if (temperature) objective.push(`Suhu ${temperature} °C`);
      if (weight) objective.push(`Berat ${weight} kg`);
      if (height) objective.push(`Tinggi ${height} cm`);
      if (smoking) objective.push(`Status merokok: ${smoking === '1' ? 'Merokok' : 'Tidak merokok'}`);
      if (physicalExam) objective.push(`Pemeriksaan fisik: ${physicalExam}`);

      const subjectiveOutput = nurseExamForm.querySelector('[data-triage-subjective]');
      const objectiveOutput = nurseExamForm.querySelector('[data-triage-objective]');
      if (subjectiveOutput) subjectiveOutput.textContent = subjective || 'Belum diisi';
      if (objectiveOutput) {
        objectiveOutput.textContent = objective.length
          ? objective.join(' · ')
          : 'Lengkapi tanda vital dan pemeriksaan fisik untuk melihat ringkasan.';
      }
    };
    const updateNurseSectionStatuses = () => {
      nurseSections.forEach((section) => {
        const status = section.querySelector('[data-section-status]');
        if (!status) return;
        const progress = sectionCompletion(section);
        section.classList.toggle('is-complete', progress.complete);
        status.textContent = progress.complete
          ? 'Lengkap'
          : `${progress.completed}/${progress.total} terisi`;
      });
    };
    const openSectionForError = (message) => {
      const lowerMessage = message.toLocaleLowerCase('id');
      let sectionName = '';
      if (lowerMessage.includes('alergi') || lowerMessage.includes('riwayat penyakit')) {
        sectionName = 'history';
      } else if (
        ['tekanan', 'suhu', 'berat badan', 'tinggi badan'].some((term) => lowerMessage.includes(term))
      ) {
        sectionName = 'vitals';
      } else if (
        ['merokok', 'subjektif', 'pemeriksaan fisik', 'soap'].some((term) => lowerMessage.includes(term))
      ) {
        sectionName = 'condition';
      }
      const section = nurseSectionByName.get(sectionName);
      if (section) section.open = true;
    };

    let invalidSectionOpened = false;
    const resetInvalidSection = () => {
      invalidSectionOpened = false;
      updateNurseSectionStatuses();
      updateNurseTriageSummary();
    };
    nurseExamForm.addEventListener('input', resetInvalidSection);
    nurseExamForm.addEventListener('change', resetInvalidSection);
    nurseExamForm.addEventListener('click', (event) => {
      if (event.target instanceof Element && event.target.closest('button[type="submit"]')) {
        invalidSectionOpened = false;
      }
    });
    nurseExamForm.addEventListener('keydown', (event) => {
      if (
        event.key === 'Enter'
        && !(event.target instanceof HTMLTextAreaElement)
      ) {
        invalidSectionOpened = false;
      }
    });
    nurseExamForm.addEventListener('invalid', (event) => {
      if (invalidSectionOpened) return;
      const section = event.target.closest('[data-nurse-section]');
      if (section) {
        section.open = true;
        invalidSectionOpened = true;
      }
    }, true);
    openSectionForError(nurseExamForm.dataset.formError || '');
    updateNurseSectionStatuses();
    updateNurseTriageSummary();

    const nurseDialog = document.getElementById('nurse-triage-dialog');
    const nurseVisitInput = nurseExamForm.elements.namedItem('kunjungan_id');
    const nurseModalPatient = nurseDialog?.querySelector('[data-nurse-modal-patient]');
    const nurseModalMeta = nurseDialog?.querySelector('[data-nurse-modal-meta]');
    const setNurseField = (name, value) => {
      const field = nurseExamForm.elements.namedItem(name);
      if (field) field.value = value || '';
    };
    const openNurseDialog = (button) => {
      if (!nurseDialog || typeof nurseDialog.showModal !== 'function') return;
      nurseExamForm.reset();
      nurseSections.forEach((section) => { section.open = false; });
      if (nurseVisitInput) nurseVisitInput.value = button.dataset.visitId || '';
      if (nurseModalPatient) nurseModalPatient.textContent = button.dataset.patientName || 'Pasien';
      if (nurseModalMeta) nurseModalMeta.textContent = button.dataset.patientMeta || '';
      setNurseField('allergy_type', button.dataset.allergyType);
      setNurseField('allergy_details', button.dataset.allergyDetails);
      setNurseField('disease_history_status', button.dataset.diseaseHistoryStatus);
      setNurseField('disease_history_name', button.dataset.diseaseHistoryName);
      setNurseField('disease_history_details', button.dataset.diseaseHistoryDetails);
      nurseExamForm.elements.namedItem('allergy_type')?.dispatchEvent(new Event('change', { bubbles: true }));
      nurseExamForm.elements.namedItem('disease_history_status')?.dispatchEvent(new Event('change', { bubbles: true }));
      updateNurseSectionStatuses();
      updateNurseTriageSummary();
      nurseDialog.showModal();
      nurseExamForm.elements.namedItem('allergy_type')?.focus();
    };

    document.querySelectorAll('[data-nurse-exam-open]').forEach((button) => {
      button.addEventListener('click', () => openNurseDialog(button));
    });
    nurseDialog?.querySelector('[data-nurse-dialog-close]')?.addEventListener('click', () => {
      nurseDialog.close();
    });
    nurseDialog?.addEventListener('click', (event) => {
      if (event.target === nurseDialog) nurseDialog.close();
    });
    if (nurseDialog?.dataset.nurseOpenOnLoad === 'true'
      && typeof nurseDialog.showModal === 'function') {
      nurseDialog.showModal();
    }
  }

  document.querySelectorAll('[data-dialog-open]').forEach((button) => {
    button.addEventListener('click', () => {
      const dialog = document.getElementById(button.dataset.dialogOpen);
      if (dialog && typeof dialog.showModal === 'function') {
        dialog.showModal();
        const firstField = dialog.querySelector('input:not([type="hidden"]), select');
        if (firstField) firstField.focus();
      }
    });
  });

  document.querySelectorAll('[data-dialog-close]').forEach((button) => {
    button.addEventListener('click', () => button.closest('dialog')?.close());
  });

  document.querySelectorAll('dialog[data-open-on-load="true"]').forEach((dialog) => {
    if (typeof dialog.showModal === 'function') dialog.showModal();
  });

  document.querySelectorAll('.user-dialog').forEach((dialog) => {
    dialog.addEventListener('click', (event) => {
      if (event.target === dialog) dialog.close();
    });
  });

  const scheduleFilter = document.getElementById('schedule-filter');
  if (scheduleFilter) {
    scheduleFilter.querySelectorAll('[name="kode_poli"], [name="tanggal"]').forEach((field) => {
      field.addEventListener('change', () => {
        if (scheduleFilter.requestSubmit) scheduleFilter.requestSubmit();
        else scheduleFilter.submit();
      });
    });
  }

  const patientSearch = document.querySelector('[data-patient-search]');
  if (patientSearch) {
    const searchInput = patientSearch.querySelector('#patient-search-input');
    const results = patientSearch.querySelector('#patient-search-results');
    const selectedId = patientSearch.querySelector('[data-selected-patient-id]');
    const selectedPatient = patientSearch.querySelector('[data-selected-patient]');
    const status = patientSearch.querySelector('[data-patient-search-status]');
    const visitForm = document.getElementById('visit-registration-form');
    const visitPatientId = visitForm.querySelector('[name="pasien_id"]');
    let searchTimer;
    let activeSearch;

    const clearSelection = () => {
      selectedId.value = '';
      visitPatientId.value = '';
      selectedPatient.hidden = true;
      selectedPatient.querySelectorAll('strong, span').forEach((node) => node.remove());
      const submit = visitForm.querySelector('button[type="submit"]');
      if (submit) submit.disabled = true;
    };

    const choosePatient = (patient) => {
      selectedId.value = String(patient.id);
      visitPatientId.value = String(patient.id);
      selectedPatient.replaceChildren();
      const name = document.createElement('strong');
      name.textContent = patient.nama;
      const identity = document.createElement('span');
      identity.textContent = `No. RM ${patient.no_rm} · NIK ${patient.nik || '—'}`;
      const changeButton = document.createElement('button');
      changeButton.type = 'button';
      changeButton.className = 'button-secondary';
      changeButton.dataset.clearPatient = '';
      changeButton.textContent = 'Ganti pasien';
      selectedPatient.append(name, identity, changeButton);
      selectedPatient.hidden = false;
      results.hidden = true;
      results.replaceChildren();
      searchInput.value = '';
      status.textContent = 'Pasien terpilih untuk kunjungan ini.';
      const submit = visitForm.querySelector('button[type="submit"]');
      if (submit && visitForm.dataset.doctorAvailable === 'true') {
        submit.disabled = false;
      }
    };

    searchInput.addEventListener('input', () => {
      clearSelection();
      results.replaceChildren();
      const query = searchInput.value.trim();
      if (query.length < 2) {
        results.hidden = true;
        status.textContent = 'Ketik minimal 2 karakter untuk mencari pasien.';
        return;
      }
      status.textContent = 'Mencari pasien...';
      window.clearTimeout(searchTimer);
      if (activeSearch) activeSearch.abort();
      searchTimer = window.setTimeout(async () => {
        activeSearch = new AbortController();
        try {
          const url = new URL(patientSearch.dataset.searchUrl, window.location.origin);
          url.searchParams.set('q', query);
          const response = await fetch(url, {
            headers: { Accept: 'application/json' },
            signal: activeSearch.signal,
          });
          if (!response.ok) throw new Error('Pencarian pasien tidak tersedia.');
          const payload = await response.json();
          results.replaceChildren();
          if (payload.results.length === 0) {
            const empty = document.createElement('li');
            empty.className = 'patient-search-empty';
            empty.textContent = 'Pasien tidak ditemukan.';
            results.append(empty);
          } else {
            payload.results.forEach((patient) => {
              const item = document.createElement('li');
              const option = document.createElement('button');
              option.type = 'button';
              option.setAttribute('role', 'option');
              option.dataset.patientId = patient.id;
              option.dataset.patientRm = patient.no_rm;
              option.dataset.patientNik = patient.nik || '';
              option.dataset.patientName = patient.nama;
              const name = document.createElement('strong');
              name.textContent = patient.nama;
              const details = document.createElement('span');
              details.textContent = `No. RM ${patient.no_rm} · NIK ${patient.nik || '—'}`;
              option.append(name, details);
              item.append(option);
              results.append(item);
            });
          }
          results.hidden = false;
          status.textContent = `${payload.results.length} hasil pencarian.`;
        } catch (error) {
          if (error.name === 'AbortError') return;
          results.hidden = true;
          status.textContent = error.message || 'Pencarian pasien gagal.';
        }
      }, 250);
    });

    results.addEventListener('click', (event) => {
      const option = event.target.closest('[data-patient-id]');
      if (!option) return;
      choosePatient({
        id: option.dataset.patientId,
        no_rm: option.dataset.patientRm,
        nik: option.dataset.patientNik,
        nama: option.dataset.patientName,
      });
    });

    selectedPatient.addEventListener('click', (event) => {
      if (!event.target.closest('[data-clear-patient]')) return;
      clearSelection();
      selectedPatient.hidden = true;
      status.textContent = 'Pilih pasien dari hasil pencarian untuk melanjutkan.';
      searchInput.focus();
    });

    visitForm.addEventListener('submit', (event) => {
      if (!selectedId.value) {
        event.preventDefault();
        status.textContent = 'Pilih pasien sebelum menyimpan pendaftaran.';
        searchInput.focus();
        return;
      }
      const submit = visitForm.querySelector('button[type="submit"]');
      if (submit) {
        submit.disabled = true;
        submit.textContent = 'Menyimpan...';
      }
    });
  }

  document.querySelectorAll('.patient-dialog form').forEach((form) => {
    form.addEventListener('submit', () => {
      const submit = form.querySelector('button[type="submit"]');
      if (submit) {
        submit.disabled = true;
        submit.textContent = 'Menyimpan...';
      }
    });
  });

  const loincSearch = document.querySelector('[data-loinc-search]');
  const loincCatalogData = document.getElementById('loinc-catalog-data');
  if (loincSearch && loincCatalogData) {
    const searchInput = loincSearch.querySelector('#loinc-search-input');
    const results = loincSearch.querySelector('#loinc-search-results');
    const selectedContainer = loincSearch.querySelector('[data-loinc-selected]');
    const hiddenSelections = loincSearch.querySelector('[data-loinc-hidden-selections]');
    const catalog = JSON.parse(loincCatalogData.textContent || '[]');
    const selected = new Map();
    let activeIndex = -1;

    const closeResults = () => {
      results.hidden = true;
      searchInput.setAttribute('aria-expanded', 'false');
      searchInput.removeAttribute('aria-activedescendant');
      activeIndex = -1;
    };

    const renderSelected = () => {
      selectedContainer.replaceChildren();
      selected.forEach((test) => {
        const item = document.createElement('span');
        item.className = 'loinc-selected-item';
        const label = document.createElement('span');
        label.textContent = `${test.nama_pemeriksaan} · LOINC ${test.loinc_code}`;
        const remove = document.createElement('button');
        remove.type = 'button';
        remove.className = 'loinc-remove-selection';
        remove.textContent = '×';
        remove.setAttribute('aria-label', `Hapus ${test.nama_pemeriksaan}`);
        remove.addEventListener('click', () => {
          selected.delete(String(test.id));
          Array.from(hiddenSelections.querySelectorAll('[data-loinc-selection]'))
            .find((input) => input.dataset.testId === String(test.id))
            ?.remove();
          renderSelected();
          searchInput.focus();
        });
        item.append(label, remove);
        selectedContainer.append(item);
      });
    };

    const selectTest = (test) => {
      const id = String(test.id);
      if (selected.has(id)) return;
      selected.set(id, test);
      const hidden = document.createElement('input');
      hidden.type = 'hidden';
      hidden.name = 'lab_test_ids';
      hidden.value = id;
      hidden.dataset.loincSelection = '';
      hidden.dataset.testId = id;
      hiddenSelections.append(hidden);
      renderSelected();
      searchInput.value = '';
      renderResults(true);
      searchInput.focus();
    };

    const renderResults = (showAll = false) => {
      const query = searchInput.value.trim().toLocaleLowerCase('id');
      const matches = catalog.filter((test) => {
        if (selected.has(String(test.id))) return false;
        if (!query && !showAll) return false;
        return !query
          || String(test.nama_pemeriksaan).toLocaleLowerCase('id').includes(query)
          || String(test.loinc_code).toLocaleLowerCase('id').includes(query);
      }).slice(0, 10);
      results.replaceChildren();
      activeIndex = -1;
      matches.forEach((test, index) => {
        const option = document.createElement('li');
        option.id = `loinc-option-${test.id}`;
        option.setAttribute('role', 'option');
        option.setAttribute('aria-selected', 'false');
        const choose = document.createElement('button');
        choose.type = 'button';
        choose.tabIndex = -1;
        choose.className = 'loinc-option-button';
        const name = document.createElement('strong');
        name.textContent = test.nama_pemeriksaan;
        const details = document.createElement('span');
        details.textContent = `LOINC ${test.loinc_code} · ${test.spesimen} · ${test.metode}`;
        choose.append(name, details);
        option.append(choose);
        option.addEventListener('mousedown', (event) => event.preventDefault());
        option.addEventListener('click', () => selectTest(test));
        results.append(option);
        option.dataset.optionIndex = String(index);
      });
      if (matches.length) {
        results.hidden = false;
        searchInput.setAttribute('aria-expanded', 'true');
      } else {
        closeResults();
      }
    };

    const activateOption = (nextIndex) => {
      const options = Array.from(results.querySelectorAll('[role="option"]'));
      if (!options.length) return;
      activeIndex = (nextIndex + options.length) % options.length;
      options.forEach((option, index) => {
        const active = index === activeIndex;
        option.setAttribute('aria-selected', String(active));
        if (active) {
          searchInput.setAttribute('aria-activedescendant', option.id);
          option.scrollIntoView({ block: 'nearest' });
        }
      });
    };

    hiddenSelections.querySelectorAll('[data-loinc-selection]').forEach((input) => {
      const test = catalog.find((item) => String(item.id) === input.dataset.testId);
      if (test) selected.set(String(test.id), test);
    });
    renderSelected();
    searchInput.addEventListener('focus', () => renderResults(true));
    searchInput.addEventListener('click', () => renderResults(true));
    searchInput.addEventListener('input', () => renderResults());
    searchInput.addEventListener('keydown', (event) => {
      if (event.key === 'ArrowDown') {
        event.preventDefault();
        if (results.hidden) renderResults(true);
        activateOption(activeIndex + 1);
      } else if (event.key === 'ArrowUp') {
        event.preventDefault();
        activateOption(activeIndex - 1);
      } else if (event.key === 'Enter' && activeIndex >= 0) {
        event.preventDefault();
        results.querySelectorAll('[role="option"]')[activeIndex]
          ?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
      } else if (event.key === 'Escape') {
        closeResults();
      }
    });
    document.addEventListener('click', (event) => {
      if (!loincSearch.contains(event.target)) closeResults();
    });
  }

  document.querySelectorAll('.user-dialog select[name="role"]').forEach((select) => {
    const form = select.closest('form');
    const doctorField = form?.querySelector('.doctor-name-field');
    const doctorControl = doctorField?.querySelector('input, select');
    if (!doctorField || !doctorControl) return;
    const syncDoctorField = () => {
      const isDoctor = select.value === 'doctor';
      doctorField.hidden = !isDoctor;
      doctorControl.required = isDoctor;
    };
    select.addEventListener('change', syncDoctorField);
    syncDoctorField();
  });

  const prescriptionMedicines = document.getElementById('prescription-medicines');
  const addPrescriptionMedicine = document.getElementById('add-prescription-medicine');
  addPrescriptionMedicine?.addEventListener('click', () => {
    const firstRow = prescriptionMedicines?.querySelector('[data-medication-row]');
    if (!firstRow || !prescriptionMedicines) return;
    const row = firstRow.cloneNode(true);
    const medicine = row.querySelector('[name="kode_obat"]');
    if (medicine) medicine.selectedIndex = 0;
    const remove = document.createElement('button');
    remove.type = 'button';
    remove.className = 'button-secondary';
    remove.dataset.removeMedication = '';
    remove.textContent = 'Hapus obat';
    row.append(remove);
    prescriptionMedicines.append(row);
  });
  prescriptionMedicines?.addEventListener('click', (event) => {
    if (!(event.target instanceof Element)) return;
    if (event.target.closest('[data-remove-medication]')) {
      event.target.closest('[data-medication-row]')?.remove();
    }
  });

  const search = document.getElementById('filter-users');
  const roleFilter = document.getElementById('filter-role');
  const statusFilter = document.getElementById('filter-status');
  const userRows = Array.from(document.querySelectorAll('.user-row'));
  const emptyFilterRow = document.getElementById('user-filter-empty');
  const resultCount = document.getElementById('user-result-count');
  const filterUsers = () => {
    if (!userRows.length) return;
    const query = (search?.value || '').trim().toLocaleLowerCase('id');
    const role = roleFilter?.value || '';
    const status = statusFilter?.value || '';
    let visible = 0;
    userRows.forEach((row) => {
      const searchableText = [
        row.dataset.name || '',
        row.dataset.email || '',
        row.dataset.username || '',
        row.dataset.role || '',
        row.dataset.roleLabel || '',
      ].join(' ').toLocaleLowerCase('id');
      const matches = searchableText.includes(query)
        && (!role || row.dataset.role === role)
        && (!status || row.dataset.status === status);
      row.hidden = !matches;
      if (matches) visible += 1;
    });
    if (emptyFilterRow) emptyFilterRow.hidden = visible !== 0;
    if (resultCount) resultCount.textContent = `${visible} pengguna`;
  };
  search?.addEventListener('input', filterUsers);
  roleFilter?.addEventListener('change', filterUsers);
  statusFilter?.addEventListener('change', filterUsers);

  const appNavigation = document.querySelector('.sidebar');
  if (appNavigation) {
    let pendingGlassPoint = null;
    let glassFrame = 0;
    const updateGlassPoint = ({ clientX, clientY, target }) => {
      const bounds = appNavigation.getBoundingClientRect();
      const toPercent = (value) => `${Math.max(0, Math.min(100, value)).toFixed(1)}%`;
      appNavigation.style.setProperty(
        '--glass-x',
        toPercent(((clientX - bounds.left) / bounds.width) * 100),
      );
      appNavigation.style.setProperty(
        '--glass-y',
        toPercent(((clientY - bounds.top) / bounds.height) * 100),
      );
      if (!(target instanceof Element)) return;
      const link = target.closest('.app-nav a');
      if (!link) return;
      const linkBounds = link.getBoundingClientRect();
      link.style.setProperty(
        '--item-light-x',
        toPercent(((clientX - linkBounds.left) / linkBounds.width) * 100),
      );
      link.style.setProperty(
        '--item-light-y',
        toPercent(((clientY - linkBounds.top) / linkBounds.height) * 100),
      );
    };
    appNavigation.addEventListener('pointermove', (event) => {
      if (!(event.target instanceof Element) || !event.target.closest('.app-nav a')) return;
      pendingGlassPoint = {
        clientX: event.clientX,
        clientY: event.clientY,
        target: event.target,
      };
      if (glassFrame) return;
      glassFrame = window.requestAnimationFrame(() => {
        glassFrame = 0;
        if (pendingGlassPoint) updateGlassPoint(pendingGlassPoint);
      });
    });
    appNavigation.addEventListener('pointerdown', (event) => {
      if (!(event.target instanceof Element) || !event.target.closest('.app-nav a')) return;
      if (glassFrame) window.cancelAnimationFrame(glassFrame);
      glassFrame = 0;
      pendingGlassPoint = null;
      appNavigation.classList.add('is-glass-pressed');
      updateGlassPoint(event);
    });
    ['pointerup', 'pointercancel', 'pointerleave'].forEach((eventName) => {
      appNavigation.addEventListener(eventName, () => {
        appNavigation.classList.remove('is-glass-pressed');
      });
    });
  }

  document.querySelectorAll('.admin-users-panel form, .user-dialog:not(.billing-payment-dialog) form').forEach((form) => {
    form.addEventListener('submit', (event) => {
      const confirmation = form.dataset.confirm;
      if (confirmation && !window.confirm(confirmation)) {
        event.preventDefault();
        return;
      }
      const submitButton = event.submitter || form.querySelector('button[type="submit"]');
      if (submitButton) {
        submitButton.disabled = true;
        submitButton.classList.add('is-loading');
        submitButton.dataset.originalText = submitButton.textContent.trim();
        submitButton.textContent = 'Memproses...';
      }
    });
  });

  const diagnosisCatalog = {
    general: [],
    kia: [],
    dental: [],
  };
  const generalCatalogElement = document.getElementById('general-diagnosis-catalog');
  const kiaCatalogElement = document.getElementById('kia-diagnosis-catalog');
  const dentalCatalogElement = document.getElementById('dental-diagnosis-catalog');
  if (generalCatalogElement) {
    diagnosisCatalog.general = JSON.parse(generalCatalogElement.textContent);
  }
  if (kiaCatalogElement) {
    diagnosisCatalog.kia = JSON.parse(kiaCatalogElement.textContent);
  }
  if (dentalCatalogElement) {
    diagnosisCatalog.dental = JSON.parse(dentalCatalogElement.textContent);
  }
  const dentalActionCatalogElement = document.getElementById('dental-action-catalog');
  const dentalActionField = document.getElementById('dental-action-field');

  const visitSelect = document.querySelector('[name="kunjungan_id"]');
  const diagnosisCode = document.querySelector('[name="kode_icd"]');
  const diagnosisName = document.querySelector('[name="nama_diagnosis"]');
  const diagnosisCatalogLabel = document.getElementById('diagnosis-catalog-label');
  if (visitSelect && diagnosisCode && diagnosisName) {
    const selectedCatalog = () => {
      const selected = visitSelect.options[visitSelect.selectedIndex];
      let clinicCode = selected?.dataset.poli?.trim().toUpperCase();
      const clinicName = (selected?.dataset.poliName || '').trim().toUpperCase();
      if (!clinicCode && /KIA/.test(clinicName)) {
        clinicCode = 'KIA';
      }
      if (!clinicCode && /GIGI|DENTAL/.test(clinicName)) {
        clinicCode = 'GIG';
      }
      const catalogKey = clinicCode === 'GIG'
        ? 'dental'
        : clinicCode === 'KIA' ? 'kia' : 'general';
      return { clinicCode, catalogKey, catalog: diagnosisCatalog[catalogKey] };
    };
    const syncFromCode = () => {
      const { catalog } = selectedCatalog();
      const match = catalog.find(
        ([code]) => code === diagnosisCode.value.trim().toUpperCase(),
      );
      diagnosisName.value = match ? match[1] : '';
    };
    const syncDiagnosisOptions = () => {
      const selected = visitSelect.options[visitSelect.selectedIndex];
      const { clinicCode, catalog } = selectedCatalog();
      const selectedCode = diagnosisCode.value;
      if (dentalActionField) {
        dentalActionField.hidden = clinicCode !== 'GIG';
      }
      if (diagnosisCatalogLabel) {
        const clinicName = !clinicCode
          ? 'Pilih poli'
          : selected.dataset.poliName || {
            GIG: 'Poli Gigi',
            KIA: 'Poli KIA',
          }[clinicCode] || 'Poli Umum';
        diagnosisCatalogLabel.textContent = `Master diagnosis: ${clinicName} · ${catalog.length} kode tersedia.`;
      }
      diagnosisCode.replaceChildren(
        new Option('Pilih diagnosis sesuai poli', ''),
        ...catalog.map(([code, name]) => {
          const option = document.createElement('option');
          option.value = code;
          option.textContent = `${code} · ${name}`;
          return option;
        }),
      );
      diagnosisCode.value = catalog.some(([code]) => code === selectedCode)
        ? selectedCode
        : '';
      syncFromCode();
    };
    visitSelect.addEventListener('change', () => {
      diagnosisCode.value = '';
      diagnosisName.value = '';
      syncDiagnosisOptions();
    });
    diagnosisCode.addEventListener('change', syncFromCode);
    syncDiagnosisOptions();
  }

  const queueCallButtons = Array.from(document.querySelectorAll('[data-queue-call]'));
  const speakAnnouncement = (text) => {
    if (!('speechSynthesis' in window)) {
      window.alert('Panggilan suara tidak didukung browser ini.');
      return;
    }
    const utterance = new SpeechSynthesisUtterance(text);
    utterance.lang = 'id-ID';
    utterance.rate = 0.9;
    window.speechSynthesis.cancel();
    window.speechSynthesis.speak(utterance);
  };
  const speakQueueCall = (button) => {
    const queueNumber = button.dataset.queueNumber || '';
    const poliName = button.dataset.poliName || '';
    const patientName = button.dataset.patientName || '';
    speakAnnouncement(
      `Nomor antrean ${queueNumber}, poli ${poliName}, atas nama ${patientName}.`
    );
  };
  queueCallButtons.forEach((button) => {
    button.addEventListener('click', () => speakQueueCall(button));
  });

  document.querySelectorAll('[data-pharmacy-call]').forEach((button) => {
    button.addEventListener('click', () => {
      const patientName = button.dataset.patientName || 'Pasien';
      speakAnnouncement(
        `Perhatian, pasien ${patientName}. Silakan mengambil obat di Farmasi.`
      );
    });
  });

  const formatRupiah = (value) => {
    const numeric = Math.max(0, Math.round(Number(value) || 0));
    return `Rp${new Intl.NumberFormat('id-ID', { maximumFractionDigits: 0 }).format(numeric)}`;
  };
  const parseIsoDate = (isoText) => {
    const match = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(isoText || '').trim());
    if (!match) return null;
    return new Date(Number(match[1]), Number(match[2]) - 1, Number(match[3]));
  };
  const shortDateFormatter = new Intl.DateTimeFormat('id-ID', {
    day: '2-digit',
    month: 'short',
    year: 'numeric',
  });
  const formatShortDate = (isoText) => {
    const parsed = parseIsoDate(isoText);
    return parsed ? shortDateFormatter.format(parsed) : String(isoText || '—');
  };
  const formatQty = (value) => {
    const numeric = Number(value);
    if (!Number.isFinite(numeric)) return '—';
    return Number.isInteger(numeric)
      ? String(numeric)
      : numeric.toLocaleString('id-ID', { maximumFractionDigits: 2 });
  };

  document.querySelectorAll('[data-rupiah]').forEach((element) => {
    element.textContent = formatRupiah(element.dataset.rupiah);
  });
  document.querySelectorAll('[data-iso-date]').forEach((element) => {
    element.textContent = formatShortDate(element.dataset.isoDate);
  });
  document.querySelectorAll('[data-date-range]').forEach((element) => {
    const start = formatShortDate(element.dataset.start);
    const end = formatShortDate(element.dataset.end);
    element.textContent = `${start} – ${end}`;
  });

  const periodToggle = document.getElementById('billing-period-toggle');
  const periodPopover = document.getElementById('billing-period-popover');
  const periodCancel = document.getElementById('billing-period-cancel');
  const periodForm = document.getElementById('billing-period-form');
  const periodError = document.getElementById('billing-period-error');
  const periodStartInput = document.getElementById('billing-filter-mulai');
  const periodEndInput = document.getElementById('billing-filter-sampai');
  if (periodToggle && periodPopover) {
    const setPeriodOpen = (open) => {
      periodPopover.hidden = !open;
      periodToggle.setAttribute('aria-expanded', String(open));
      if (periodError) {
        periodError.hidden = true;
        periodError.textContent = '';
      }
      if (open) periodStartInput?.focus();
    };
    periodToggle.addEventListener('click', () => {
      setPeriodOpen(periodPopover.hidden);
    });
    periodCancel?.addEventListener('click', () => {
      setPeriodOpen(false);
      periodToggle.focus();
    });
    document.addEventListener('keydown', (event) => {
      if (event.key === 'Escape' && !periodPopover.hidden) {
        setPeriodOpen(false);
        periodToggle.focus();
      }
    });
    periodForm?.addEventListener('submit', (event) => {
      if (periodStartInput && periodEndInput && periodStartInput.value && periodEndInput.value) {
        if (periodStartInput.value > periodEndInput.value) {
          event.preventDefault();
          if (periodError) {
            periodError.textContent = 'Tanggal awal tidak boleh melewati tanggal akhir.';
            periodError.hidden = false;
          }
          periodEndInput.focus();
        }
      }
    });
  }

  const billingTabButtons = Array.from(document.querySelectorAll('[data-billing-tab]'));
  const billingRows = Array.from(document.querySelectorAll('.billing-row'));
  const billingEmptyRow = document.getElementById('billing-filter-empty');
  const billingEmptyText = document.getElementById('billing-filter-empty-text');
  const billingTabContext = document.getElementById('billing-tab-context');
  const billingStatusInputs = Array.from(document.querySelectorAll('[data-billing-status-input]'));

  const updateBillingTabContext = (tabKey, visibleCount) => {
    if (!billingTabContext) return;
    const totalUnpaid = Number(billingTabContext.dataset.totalBelumBayar || 0);
    const totalPaid = Number(billingTabContext.dataset.totalLunas || 0);
    const totalDebt = Number(billingTabContext.dataset.totalTunggakan || 0);
    const incompleteCount = Number(billingTabContext.dataset.countIncomplete || 0);
    if (tabKey === 'belum_bayar') {
      const tariffNote = incompleteCount > 0
        ? ` · ${incompleteCount} menunggu kelengkapan tarif Admin`
        : '';
      billingTabContext.textContent = `${visibleCount} tagihan belum dibayar · Total ${formatRupiah(totalUnpaid)}${tariffNote}.`;
    } else if (tabKey === 'lunas') {
      billingTabContext.textContent = `${visibleCount} tagihan sudah lunas · Total diterima ${formatRupiah(totalPaid)}.`;
    } else if (tabKey === 'tunggakan') {
      const tariffNote = incompleteCount > 0 && visibleCount === 0
        ? ` (${incompleteCount} kunjungan masih menunggu kelengkapan tarif Admin)`
        : '';
      billingTabContext.textContent = `${visibleCount} tagihan memiliki tunggakan · Total sisa pembayaran ${formatRupiah(totalDebt)}${tariffNote}.`;
    } else {
      billingTabContext.textContent = `Menampilkan ${visibleCount} tagihan pada periode aktif.`;
    }
  };

  const applyBillingTab = (tabKey, syncHistory = true) => {
    const normalized = ['semua', 'belum_bayar', 'lunas', 'tunggakan'].includes(tabKey)
      ? tabKey
      : 'semua';
    billingTabButtons.forEach((button) => {
      const active = button.dataset.billingTab === normalized;
      button.classList.toggle('is-active', active);
      button.setAttribute('aria-selected', String(active));
    });
    billingStatusInputs.forEach((input) => {
      input.value = normalized;
    });
    let visibleCount = 0;
    billingRows.forEach((row) => {
      const rowStatus = row.dataset.status || 'belum_bayar';
      const hasDebt = row.dataset.hasDebt === '1';
      let visible = true;
      if (normalized === 'belum_bayar') visible = rowStatus !== 'lunas';
      else if (normalized === 'lunas') visible = rowStatus === 'lunas';
      else if (normalized === 'tunggakan') visible = rowStatus !== 'lunas' && hasDebt;
      row.hidden = !visible;
      if (visible) visibleCount += 1;
    });
    if (billingEmptyRow && !billingEmptyRow.dataset.periodEmpty) {
      billingEmptyRow.hidden = visibleCount > 0;
      if (billingEmptyText) {
        const emptyMessages = {
          semua: 'Belum ada kunjungan bertagihan pada periode ini.',
          belum_bayar: 'Semua tagihan pada periode ini sudah diselesaikan.',
          lunas: 'Belum ada tagihan berstatus lunas pada periode ini.',
          tunggakan: 'Tidak ada tunggakan pembayaran pada periode ini.',
        };
        billingEmptyText.textContent = emptyMessages[normalized] || emptyMessages.semua;
      }
    }
    updateBillingTabContext(normalized, visibleCount);
    if (syncHistory && window.history && typeof window.history.replaceState === 'function') {
      const url = new URL(window.location.href);
      if (normalized === 'semua') url.searchParams.delete('status');
      else url.searchParams.set('status', normalized);
      window.history.replaceState({}, '', url.toString());
    }
  };

  if (billingTabButtons.length) {
    const initialTab = billingTabButtons.find((btn) => btn.classList.contains('is-active'))?.dataset.billingTab || 'semua';
    applyBillingTab(initialTab, false);
    billingTabButtons.forEach((button) => {
      button.addEventListener('click', () => applyBillingTab(button.dataset.billingTab, true));
    });
  }

  const billingInvoicesElement = document.getElementById('billing-invoices-data');
  const billingDialog = document.getElementById('billing-payment-dialog');
  if (billingInvoicesElement && billingDialog) {
    const invoiceList = JSON.parse(billingInvoicesElement.textContent || '[]');
    const invoiceMap = new Map(invoiceList.map((inv) => [String(inv.id), inv]));
    const modalEyebrow = document.getElementById('billing-dialog-eyebrow');
    const modalTitle = document.getElementById('billing-dialog-title');
    const modalPatientName = billingDialog.querySelector('[data-modal-patient-name]');
    const modalPatientMeta = billingDialog.querySelector('[data-modal-patient-meta]');
    const modalVisitId = billingDialog.querySelector('[data-modal-visit-id]');
    const modalVisitDate = billingDialog.querySelector('[data-modal-visit-date]');
    const modalStatusWrap = billingDialog.querySelector('[data-modal-status-badge]');
    const modalItemsBody = document.getElementById('billing-modal-items-body');
    const modalHistorySection = document.getElementById('billing-modal-history-section');
    const modalPaymentsList = document.getElementById('billing-modal-payments-list');
    const modalTotal = document.getElementById('billing-modal-total');
    const modalPaid = document.getElementById('billing-modal-paid');
    const modalRemaining = document.getElementById('billing-modal-remaining');
    const modalOverpaidNote = document.getElementById('billing-modal-overpaid-note');
    const modalTariffAlert = document.getElementById('billing-modal-tariff-alert');
    const paymentForm = document.getElementById('billing-payment-form');
    const modalFields = document.getElementById('billing-modal-fields');
    const modalAmountInput = document.getElementById('modal-jumlah-bayar');
    const modalAmountHint = document.getElementById('modal-amount-hint');
    const modalMethodSelect = document.getElementById('modal-metode-pembayaran');
    const modalAmountError = document.getElementById('modal-amount-error');
    const modalCancelBtn = document.getElementById('modal-cancel-btn');
    const modalReceiptLink = document.getElementById('modal-receipt-link');
    const modalSubmitBtn = document.getElementById('modal-submit-btn');

    let activeInvoice = null;

    const clearModalError = () => {
      if (!modalAmountError) return;
      modalAmountError.hidden = true;
      modalAmountError.textContent = '';
    };

    const showModalError = (message) => {
      if (!modalAmountError) return;
      modalAmountError.textContent = message;
      modalAmountError.hidden = false;
    };

    const createBadgeElement = (className, label) => {
      const badge = document.createElement('span');
      badge.className = `billing-badge ${className}`;
      const dot = document.createElement('span');
      dot.setAttribute('aria-hidden', 'true');
      badge.append(dot, document.createTextNode(label));
      return badge;
    };

    const validatePaymentAmount = () => {
      if (!activeInvoice || activeInvoice.status === 'lunas') return true;
      const remaining = Math.max(0, Math.round(Number(activeInvoice.sisa_tagihan) || 0));
      if (activeInvoice.tarif_belum_diatur > 0) {
        showModalError('Tarif belum lengkap. Minta Admin melengkapi tarif sebelum konfirmasi pembayaran.');
        return false;
      }
      if (remaining <= 0) {
        showModalError('Tagihan ini tidak memiliki sisa pembayaran yang perlu dicatat.');
        return false;
      }
      const rawValue = (modalAmountInput?.value || '').trim();
      const parsed = Number(rawValue);
      if (!rawValue || !Number.isFinite(parsed) || parsed <= 0) {
        showModalError('Nominal pembayaran harus berupa angka positif lebih dari Rp0.');
        return false;
      }
      if (parsed > remaining) {
        showModalError(`Nominal pembayaran tidak boleh melebihi sisa tagihan (${formatRupiah(remaining)}).`);
        return false;
      }
      clearModalError();
      return true;
    };

    const populatePaymentModal = (invoice) => {
      activeInvoice = invoice;
      const isPaid = invoice.status === 'lunas';
      const unpricedCount = Number(invoice.tarif_belum_diatur || 0);
      const remaining = Math.max(0, Math.round(Number(invoice.sisa_tagihan) || 0));
      const overpaid = Math.max(0, Math.round(Number(invoice.kelebihan_bayar) || 0));

      if (modalEyebrow) modalEyebrow.textContent = isPaid ? 'RINCIAN TAGIHAN' : 'PEMBAYARAN TAGIHAN';
      if (modalTitle) {
        modalTitle.textContent = isPaid
          ? `Rincian Tagihan Kunjungan #${invoice.kunjungan_id}`
          : `Proses Pembayaran Kunjungan #${invoice.kunjungan_id}`;
      }
      if (modalPatientName) modalPatientName.textContent = invoice.nama;
      if (modalPatientMeta) modalPatientMeta.textContent = `${invoice.no_rm} · ${invoice.cara_bayar}`;
      if (modalVisitId) modalVisitId.textContent = `#${invoice.kunjungan_id}`;
      if (modalVisitDate) modalVisitDate.textContent = formatShortDate(invoice.tanggal);
      if (modalStatusWrap) {
        modalStatusWrap.replaceChildren(
          isPaid
            ? createBadgeElement('is-paid', 'Lunas')
            : unpricedCount > 0
              ? createBadgeElement('is-incomplete', 'Tarif belum lengkap')
              : invoice.is_partial
                ? createBadgeElement('is-partial', 'Belum dibayar (Sebagian)')
                : createBadgeElement('is-unpaid', 'Belum dibayar')
        );
      }

      if (modalItemsBody) {
        const items = Array.isArray(invoice.items) ? invoice.items : [];
        if (!items.length) {
          const emptyRow = document.createElement('tr');
          const emptyCell = document.createElement('td');
          emptyCell.colSpan = 5;
          emptyCell.textContent = 'Belum ada rincian komponen biaya.';
          emptyRow.append(emptyCell);
          modalItemsBody.replaceChildren(emptyRow);
        } else {
          modalItemsBody.replaceChildren(
            ...items.map((item) => {
              const tr = document.createElement('tr');
              const isUnpriced = item.subtotal === null || item.subtotal === undefined;
              if (isUnpriced) tr.className = 'is-unpriced-row';

              const tdType = document.createElement('td');
              tdType.textContent = item.jenis_label || item.jenis;

              const tdDesc = document.createElement('td');
              tdDesc.textContent = item.deskripsi || '—';

              const tdQty = document.createElement('td');
              tdQty.className = 'is-numeric';
              tdQty.textContent = formatQty(item.jumlah);

              const tdPrice = document.createElement('td');
              tdPrice.className = 'is-numeric';
              if (item.harga_satuan === null || item.harga_satuan === undefined) {
                tdPrice.append(createBadgeElement('is-incomplete', 'Belum diatur'));
              } else {
                tdPrice.textContent = formatRupiah(item.harga_satuan);
              }

              const tdSubtotal = document.createElement('td');
              tdSubtotal.className = 'is-numeric';
              tdSubtotal.textContent = isUnpriced ? '—' : formatRupiah(item.subtotal);

              tr.append(tdType, tdDesc, tdQty, tdPrice, tdSubtotal);
              return tr;
            })
          );
        }
      }

      if (modalHistorySection && modalPaymentsList) {
        const payments = Array.isArray(invoice.payments) ? invoice.payments : [];
        modalHistorySection.hidden = payments.length === 0;
        modalPaymentsList.replaceChildren(
          ...payments.map((payment) => {
            const li = document.createElement('li');
            const left = document.createElement('span');
            left.textContent = `${payment.metode} · ${payment.diterima_oleh || 'Kasir'} (${formatShortDate(payment.diterima_pada)})`;
            const right = document.createElement('strong');
            right.textContent = formatRupiah(payment.jumlah);
            li.append(left, right);
            return li;
          })
        );
      }

      if (modalTotal) modalTotal.textContent = formatRupiah(invoice.total_tagihan);
      if (modalPaid) modalPaid.textContent = formatRupiah(invoice.total_bayar);
      if (modalRemaining) modalRemaining.textContent = formatRupiah(remaining);

      if (modalOverpaidNote) {
        if (overpaid > 0) {
          modalOverpaidNote.textContent = `Pembayaran tercatat sebelumnya (${formatRupiah(invoice.total_bayar)}) melebihi total komponen bertarif saat ini sebesar ${formatRupiah(overpaid)}. Sisa pembayaran dihitung Rp0.`;
          modalOverpaidNote.hidden = false;
        } else {
          modalOverpaidNote.hidden = true;
          modalOverpaidNote.textContent = '';
        }
      }

      if (modalTariffAlert) {
        if (unpricedCount > 0) {
          modalTariffAlert.textContent = `Pembayaran belum dapat dikonfirmasi karena terdapat ${unpricedCount} komponen yang tarifnya belum diatur. Hubungi Admin untuk melengkapi tarif pada menu Tarif & Identitas Klinik.`;
          modalTariffAlert.hidden = false;
        } else {
          modalTariffAlert.hidden = true;
          modalTariffAlert.textContent = '';
        }
      }

      if (paymentForm) paymentForm.action = invoice.pay_url;
      if (modalReceiptLink) modalReceiptLink.href = invoice.receipt_url;
      clearModalError();

      if (modalSubmitBtn) {
        modalSubmitBtn.classList.remove('is-loading');
        modalSubmitBtn.textContent = 'Konfirmasi Pembayaran';
      }

      if (isPaid) {
        if (modalFields) modalFields.hidden = true;
        if (modalSubmitBtn) modalSubmitBtn.hidden = true;
        if (modalCancelBtn) modalCancelBtn.textContent = 'Tutup';
      } else {
        if (modalFields) modalFields.hidden = false;
        if (modalSubmitBtn) modalSubmitBtn.hidden = false;
        if (modalCancelBtn) modalCancelBtn.textContent = 'Batal';

        const blocked = unpricedCount > 0 || remaining <= 0;
        if (modalAmountInput) {
          modalAmountInput.max = String(remaining);
          modalAmountInput.value = blocked ? '' : String(remaining);
          modalAmountInput.placeholder = blocked ? 'Tidak dapat diproses' : String(remaining);
          modalAmountInput.disabled = blocked;
        }
        if (modalMethodSelect) {
          modalMethodSelect.value = 'Tunai';
          modalMethodSelect.disabled = blocked;
        }
        if (modalSubmitBtn) {
          modalSubmitBtn.disabled = blocked;
        }
        if (modalAmountHint) {
          modalAmountHint.textContent = unpricedCount > 0
            ? 'Menunggu Admin melengkapi seluruh tarif sebelum pembayaran dapat dikonfirmasi.'
            : remaining <= 0
              ? 'Tidak ada sisa tagihan yang perlu dibayarkan.'
              : `Maksimal sisa tagihan yang dapat dibayarkan: ${formatRupiah(remaining)}`;
        }
      }
    };

    document.querySelectorAll('[data-billing-pay-open]').forEach((button) => {
      button.addEventListener('click', () => {
        const invoice = invoiceMap.get(String(button.dataset.billingPayOpen));
        if (!invoice || typeof billingDialog.showModal !== 'function') return;
        populatePaymentModal(invoice);
        billingDialog.showModal();
        if (invoice.status !== 'lunas' && modalAmountInput && !modalAmountInput.disabled) {
          modalAmountInput.focus();
          modalAmountInput.select();
        } else {
          modalCancelBtn?.focus();
        }
      });
    });

    billingDialog.querySelectorAll('[data-billing-modal-close]').forEach((button) => {
      button.addEventListener('click', () => billingDialog.close());
    });
    billingDialog.addEventListener('click', (event) => {
      if (event.target === billingDialog) billingDialog.close();
    });
    billingDialog.addEventListener('close', () => {
      activeInvoice = null;
      clearModalError();
    });

    modalAmountInput?.addEventListener('input', () => {
      if (!activeInvoice) return;
      const raw = modalAmountInput.value.trim();
      if (!raw) {
        clearModalError();
        return;
      }
      validatePaymentAmount();
    });

    paymentForm?.addEventListener('submit', (event) => {
      if (!validatePaymentAmount()) {
        event.preventDefault();
        modalAmountInput?.focus();
        return;
      }
      if (modalSubmitBtn) {
        modalSubmitBtn.disabled = true;
        modalSubmitBtn.classList.add('is-loading');
        modalSubmitBtn.textContent = 'Memproses...';
      }
    });
  }

})();
