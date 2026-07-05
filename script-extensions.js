// ==================== CALENDÁRIO DE LANÇAMENTOS (ComicVine) ====================
// Este arquivo complementa script.js sem alterar sua lógica existente.

function formatReleaseDate(isoDate) {
    if (!isoDate) return 'Data desconhecida';
    try {
        const [y, m, d] = isoDate.split('-');
        const dt = new Date(Number(y), Number(m) - 1, Number(d));
        return dt.toLocaleDateString('pt-BR', { day: '2-digit', month: 'short', year: 'numeric' });
    } catch {
        return isoDate;
    }
}

function releaseCardHTML(item, showSeriesTitle) {
    const statusClass = item.is_released ? 'release-status-released' : 'release-status-upcoming';
    const statusText  = item.is_released ? '✅ Lançada' : '🔜 Em breve';
    const ownedBadge  = item.is_owned
        ? '<span class="release-owned-badge">📥 Você já tem</span>'
        : (item.is_released ? '<span class="release-missing-badge">❌ Ainda não tem</span>' : '');

    const titleLine = showSeriesTitle
        ? `<div class="release-card-series" onclick="showSeriesDetail(${item.series_id})">${escapeHtmlRel(item.series_title)}</div>`
        : '';

    return `
        <div class="release-card ${statusClass}">
            ${titleLine}
            <div class="release-card-row">
                <span class="release-card-issue">#${item.issue_number}${item.issue_title ? ' — ' + escapeHtmlRel(item.issue_title) : ''}</span>
                <span class="release-card-date">${formatReleaseDate(item.release_date)}</span>
            </div>
            <div class="release-card-footer">
                <span class="release-status-tag">${statusText}</span>
                ${ownedBadge}
            </div>
        </div>
    `;
}

function escapeHtmlRel(str) {
    if (!str) return '';
    const div = document.createElement('div');
    div.textContent = str;
    return div.innerHTML;
}

// ==================== VIEW GLOBAL: LANÇAMENTOS ====================

async function showReleasesView() {
    document.getElementById('home-view').style.display = 'none';
    document.getElementById('detail-view').style.display = 'none';
    const filtersSection = document.getElementById('filters-section');
    filtersSection.style.display = 'none';
    filtersSection.style.visibility = 'hidden';
    document.getElementById('releases-view').style.display = 'block';
    document.getElementById('btn-back').style.display = 'inline-flex';
    document.body.classList.add('detail-page');
    window.scrollTo({ top: 0, behavior: 'smooth' });

    await loadGlobalReleases();
}

async function loadGlobalReleases() {
    const upcomingList  = document.getElementById('upcoming-releases-list');
    const recentList    = document.getElementById('recent-releases-list');
    const upcomingEmpty = document.getElementById('upcoming-releases-empty');
    const recentEmpty   = document.getElementById('recent-releases-empty');

    upcomingList.innerHTML = '<div class="releases-loading">Carregando…</div>';
    recentList.innerHTML   = '<div class="releases-loading">Carregando…</div>';

    try {
        const data = await fetchAPI('/releases?days_ahead=120&days_behind=45');

        if (data.upcoming.length === 0) {
            upcomingList.innerHTML = '';
            upcomingEmpty.style.display = 'block';
        } else {
            upcomingEmpty.style.display = 'none';
            upcomingList.innerHTML = data.upcoming.map(r => releaseCardHTML(r, true)).join('');
        }

        if (data.recent_released.length === 0) {
            recentList.innerHTML = '';
            recentEmpty.style.display = 'block';
        } else {
            recentEmpty.style.display = 'none';
            recentList.innerHTML = data.recent_released.map(r => releaseCardHTML(r, true)).join('');
        }
    } catch (error) {
        console.error('Erro ao carregar lançamentos:', error);
        upcomingList.innerHTML = '<div class="releases-loading">Erro ao carregar lançamentos.</div>';
        recentList.innerHTML = '';
    }
}

// ==================== CALENDÁRIO NA PÁGINA DA SÉRIE ====================

async function loadSeriesReleaseCalendar(seriesId) {
    const listEl   = document.getElementById('release-calendar-list');
    const emptyEl  = document.getElementById('release-calendar-empty');
    const syncedEl = document.getElementById('release-calendar-synced');
    const actionsEl = document.getElementById('release-calendar-actions');

    listEl.innerHTML = '<div class="releases-loading">Carregando…</div>';
    emptyEl.style.display = 'none';
    syncedEl.style.display = 'none';

    try {
        const data = await fetchAPI(`/series/${seriesId}/releases`);

        if (!data.linked) {
            listEl.innerHTML = '';
            emptyEl.style.display = 'block';
            actionsEl.innerHTML = `<button class="i-btn ib-g btn-sync-inline" onclick="openComicVineLinkModal()">🔗 Vincular ComicVine</button>`;
            return;
        }

        actionsEl.innerHTML = `
            <button class="i-btn ib-b btn-sync-inline" onclick="syncSeriesReleases(${seriesId})">🔄 Sincronizar</button>
            <button class="i-btn ib-r btn-sync-inline" onclick="unlinkComicVine(${seriesId})">✕ Desvincular</button>
        `;

        if (data.synced_at) {
            const d = new Date(data.synced_at);
            syncedEl.textContent = `Última sincronização: ${d.toLocaleDateString('pt-BR')} ${d.toLocaleTimeString('pt-BR', {hour:'2-digit', minute:'2-digit'})}`;
            syncedEl.style.display = 'block';
        }

        if (data.releases.length === 0) {
            listEl.innerHTML = '';
            emptyEl.innerHTML = '<span>🗓️</span><p>Série vinculada, mas ainda sem dados. Clique em "Sincronizar".</p>';
            emptyEl.style.display = 'block';
            return;
        }

        // Mostra só os próximos lançamentos + os últimos 5 já lançados, para não poluir a tela
        const upcoming = data.releases.filter(r => !r.is_released);
        const released = data.releases.filter(r => r.is_released).slice(-5).reverse();

        listEl.innerHTML = [...upcoming, ...released].map(r => releaseCardHTML(r, false)).join('');
    } catch (error) {
        console.error('Erro ao carregar calendário da série:', error);
        listEl.innerHTML = '<div class="releases-loading">Erro ao carregar calendário.</div>';
    }
}

async function syncSeriesReleases(seriesId) {
    try {
        const result = await fetchAPI(`/series/${seriesId}/sync-releases`, { method: 'POST' });
        const missing = result.missing_issues_added || 0;
        const missingMsg = missing > 0
            ? ` ${missing} edição(ões) que você ainda não tinha foram adicionadas em "Edições" como não baixadas.`
            : '';
        alert(`✅ Sincronizado! ${result.total_synced} edições (${result.released} lançadas, ${result.upcoming} futuras).${missingMsg}`);
        // loadSeriesDetail já recarrega o calendário de lançamentos, a grade de
        // "Edições" e os contadores da série (total/baixadas), então as novas
        // edições "não baixadas" criadas pela sincronização aparecem na hora.
        if (typeof loadSeriesDetail === 'function') {
            await loadSeriesDetail(seriesId);
        } else {
            loadSeriesReleaseCalendar(seriesId);
        }
    } catch (error) {
        alert(`Erro ao sincronizar: ${error.message}`);
    }
}

async function unlinkComicVine(seriesId) {
    if (!confirm('Remover o vínculo com a ComicVine desta série?')) return;
    try {
        await fetchAPI(`/series/${seriesId}/comicvine-link`, { method: 'DELETE' });
        loadSeriesReleaseCalendar(seriesId);
    } catch (error) {
        alert(`Erro ao desvincular: ${error.message}`);
    }
}

// ==================== MODAL: BUSCAR E VINCULAR NA COMICVINE ====================

function openComicVineLinkModal() {
    const modal = document.getElementById('comicvine-modal');
    modal.classList.add('active');
    document.getElementById('cv-search-results').innerHTML = '';
    const input = document.getElementById('cv-search-input');
    input.value = (currentSeries && currentSeries.title) ? currentSeries.title : '';
    setTimeout(() => input.focus(), 100);
}

function closeComicVineLinkModal() {
    document.getElementById('comicvine-modal').classList.remove('active');
}

async function searchComicVineVolumes() {
    const query = document.getElementById('cv-search-input').value.trim();
    const resultsEl = document.getElementById('cv-search-results');
    if (!query) return;

    resultsEl.innerHTML = '<div class="releases-loading">Buscando…</div>';

    try {
        const data = await fetchAPI(`/comicvine/search?query=${encodeURIComponent(query)}`);
        if (data.results.length === 0) {
            resultsEl.innerHTML = '<div class="releases-loading">Nenhum resultado encontrado.</div>';
            return;
        }
        resultsEl.innerHTML = data.results.map(v => `
            <div class="cv-result-item" onclick="linkComicVineVolume('${v.comicvine_volume_id}', this)">
                ${v.image_url ? `<img src="${v.image_url}" alt="">` : '<div class="cv-result-noimg">📖</div>'}
                <div class="cv-result-info">
                    <div class="cv-result-name">${escapeHtmlRel(v.name)}</div>
                    <div class="cv-result-meta">${v.publisher ? escapeHtmlRel(v.publisher) + ' · ' : ''}${v.start_year || '?'} · ${v.count_of_issues ?? '?'} edições</div>
                </div>
                <button class="cv-result-link-btn">Vincular</button>
            </div>
        `).join('');
    } catch (error) {
        resultsEl.innerHTML = `<div class="releases-loading">Erro: ${error.message}</div>`;
    }
}

async function linkComicVineVolume(volumeId) {
    if (!currentSeriesId) return;
    try {
        await fetchAPI(`/series/${currentSeriesId}/comicvine-link`, {
            method: 'POST',
            body: JSON.stringify({ comicvine_volume_id: volumeId }),
        });
        closeComicVineLinkModal();
        await syncSeriesReleases(currentSeriesId);
    } catch (error) {
        alert(`Erro ao vincular: ${error.message}`);
    }
}
