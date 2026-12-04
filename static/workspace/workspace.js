"use strict";
const view = document.querySelector("#view");
const note = document.querySelector("#status");
const nav = document.querySelector("#nav");
const menu = document.querySelector("#nav-toggle");
menu.addEventListener("click", () => {
    menu.setAttribute("aria-expanded", String(menu.getAttribute("aria-expanded") !== "true"));
});
document.querySelector(".sidebar").addEventListener("keydown", event => {
    if (event.key === "Escape" && menu.getAttribute("aria-expanded") === "true") {
        menu.setAttribute("aria-expanded","false");
        menu.focus();
    }
});
// Older bookmarks and browsers with the previous /analyze redirect reach this fragment.
if (location.pathname === "/dashboard" && location.hash === "#import") {
    history.replaceState(null, "", "/analyze");
}
const path = location.pathname;
let token;
let refreshTask;
function element(tag, value) {
    const node = document.createElement(tag);
    node.textContent = value;
    return node;
}
function link(label, href) {
    const node = element("a", label);
    node.href = href;
    return node;
}
const ICONS = {
    dashboard: '<path d="M3 3h7v9H3zM14 3h7v5h-7zM14 12h7v9h-7zM3 16h7v5H3z"/>',
    analyze: '<circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/>',
    search: '<path d="M12 3v3M12 18v3M3 12h3M18 12h3M5.6 5.6l2.1 2.1M16.3 16.3l2.1 2.1M5.6 18.4l2.1-2.1M16.3 7.7l2.1-2.1"/>',
    compare: '<path d="M8 3v18M16 3v18M3 8h5M16 16h5M3 16h5M16 8h5"/>',
    profile: '<circle cx="12" cy="8" r="4"/><path d="M4 21c1.5-4 4.5-6 8-6s6.5 2 8 6"/>',
    signout: '<path d="M15 4h4v16h-4M10 8l-4 4 4 4M6 12h11"/>',
    home: '<path d="m3 11 9-7 9 7v9h-6v-6H9v6H3z"/>',
};
function icon(name) {
    const holder = element("span", "");
    holder.className = "nav-icon";
    holder.setAttribute("aria-hidden", "true");
    holder.innerHTML = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">' + ICONS[name] + "</svg>";
    return holder;
}
function navLink(label, href, name) {
    const node = link("", href);
    node.append(icon(name), element("span", label));
    return node;
}
function report(error) {
    note.dataset.state = "error";
    note.textContent = error.message;
}
function button(label, action) {
    const node = element("button", label);
    node.onclick = async () => {
        node.disabled = true;
        try { await action(); } catch (error) { report(error); }
        finally { node.disabled = false; }
    };
    return node;
}
async function request(url, method = "GET", data, retry = true) {
    const headers = {};
    if (token) headers.Authorization = "Bearer " + token;
    if (data !== undefined) headers["Content-Type"] = "application/json";
    const res = await fetch("/api/v1" + url, {method, headers, body:JSON.stringify(data)});
    if (res.status === 401 && retry && !["/auth/login","/auth/register","/auth/refresh"].includes(url)) {
        await refresh();
        return request(url, method, data, false);
    }
    if (res.status === 204) return;
    if (res.ok && res.headers.get("content-type")?.includes("application/x-ndjson")) return res;
    if (res.ok && res.headers.has("content-disposition")) return res.blob();
    const body = await res.json();
    if (!res.ok) throw new Error(Array.isArray(body.detail) ? body.detail.map(e => e.msg).join(". ") : body.detail || "Request failed.");
    return body;
}
async function refresh() {
    if (!refreshTask) refreshTask = request("/auth/refresh","POST",undefined,false)
        .then(data => { token = data.access_token; }).finally(() => { refreshTask = null; });
    return refreshTask;
}
function template(id) { view.replaceChildren(document.getElementById(id).content.cloneNode(true)); }
function form(node, action) {
    node.onsubmit = async event => {
        event.preventDefault();
        delete note.dataset.state;
        note.textContent = "";
        const submit = node.querySelector("button");
        submit.disabled = true;
        try { await action(Object.fromEntries(new FormData(node))); } catch (error) { report(error); }
        finally { submit.disabled = false; }
    };
}
function title(label, eyebrow = "") {
    document.querySelector("h1").textContent = label;
    document.querySelector("#eyebrow").textContent = eyebrow;
    document.title = label + " · RepoLens AI";
}
function initials(repo) { return (repo.name || "?").replace(/[^a-z0-9]/gi, "").slice(0, 2) || "?"; }
function authPage() {
    const register = path === "/register";
    title(register ? "Create your account" : "Sign in", "RepoLens");
    template("auth");
    const f = view.querySelector("form");
    f.password.autocomplete = register ? "new-password" : "current-password";
    f.password.minLength = register ? 12 : 1;
    f.querySelector("button").textContent = register ? "Create account" : "Sign in";
    form(f, async data => {
        await request(register ? "/auth/register" : "/auth/login","POST",data);
        location.replace("/dashboard");
    });
}
function recovery() {
    const secret = new URLSearchParams(location.hash.slice(1)).get("token");
    history.replaceState(null,"",path);
    title("Reset your password");
    template(secret ? "reset" : "recover");
    form(view.querySelector("form"), async data => {
        if (secret) { await request("/auth/reset-password","POST",{...data,token:secret}); location.assign("/login"); }
        else { note.textContent = (await request("/auth/forgot-password","POST",data)).message; }
    });
}
async function dashboard() {
    title("RepoLens", "Dashboard");
    template("dashboard");
    const list = view.querySelector(".recent-repos");
    const empty = view.querySelector(".recent-empty");
    try {
        const repos = await request("/repositories?count=6");
        list.replaceChildren(...repos.map(repositoryCard));
        empty.textContent = repos.length ? "" : "No repositories yet. Choose Analyze to import your first one.";
    } catch (error) { empty.textContent = "Repositories could not be loaded. " + error.message; }
}
function repositoryCard(repo) {
    const item = element("li","");
    item.dataset.id = repo.id;
    const base = "/repositories/"+repo.id;
    const avatar = element("span",initials(repo));
    avatar.className = "repo-avatar";
    avatar.setAttribute("aria-hidden","true");
    const name = link(repo.owner+"/"+repo.name,base);
    const meta = element("small",repo.default_branch+" · "+repo.visibility+(repo.description ? " · "+repo.description : ""));
    const actions = element("div","");
    actions.className = "repo-actions";
    actions.append(link("Analysis history",base+"/analyzing"));
    item.append(avatar,name,actions,meta);
    return item;
}
async function analyzePage() {
    title("Analyze", "Import a repository");
    const library = element("section","");
    library.className = "panel library history-section";
    const libraryHead = element("div","");
    libraryHead.className = "section-heading";
    libraryHead.append(element("h2","Repositories"));
    library.append(libraryHead);
    const importBox = element("div","");
    importBox.id = "import";
    importBox.className = "import-box";
    const submit = element("form","");
    const label = element("label","GitHub repository URL");
    const url = element("input","");
    url.type = "url";
    url.name = "url";
    url.required = true;
    url.placeholder = "https://github.com/owner/repository";
    label.append(url);
    const pending = sessionStorage.getItem("repolens.submission");
    if (pending) {
        url.value = pending;
        sessionStorage.removeItem("repolens.submission");
    }
    const start = element("button","Analyze repository");
    submit.append(label,start);
    const advanced = element("button","Choose a branch or commit");
    advanced.className = "secondary";
    advanced.setAttribute("aria-pressed","false");
    const selection = document.createElement("form");
    selection.className = "branch-selection";
    selection.hidden = true;
    selection.innerHTML = `
        <h3></h3>
        <label>Branch<input name="branch" list="branches" required></label><datalist id="branches"></datalist>
        <label>Commit SHA (leave empty for branch head)<input name="sha" list="commits" pattern="[0-9a-f]{40}"></label><datalist id="commits"></datalist>
        <p>Ingest supported text source at this commit. Binary, generated, oversized and sensitive files are filtered.</p><button>Start ingestion</button>`;
    const branch = selection.elements.branch;
    const sha = selection.elements.sha;
    const branches = selection.querySelector("#branches");
    const commits = selection.querySelector("#commits");
    let selectedRepo;
    let revision = 0;
    function resetSelection() {
        revision++;
        selectedRepo = null;
        selection.hidden = true;
        branches.replaceChildren();
        commits.replaceChildren();
    }
    url.oninput = resetSelection;
    advanced.onclick = () => {
        resetSelection();
        const enabled = advanced.getAttribute("aria-pressed") !== "true";
        advanced.setAttribute("aria-pressed",String(enabled));
        start.textContent = enabled ? "Load repository" : "Analyze repository";
        url.focus();
    };
    const tracker = element("div","");
    importBox.append(submit,advanced,selection,tracker);
    importBox.prepend(element("h2","Analyze a repository"));
    const layout = element("div","");
    layout.className = "analyze-layout";
    layout.append(importBox,library);
    view.append(layout);
    async function suggestCommits() {
        const repo = selectedRepo;
        const name = branch.value;
        commits.replaceChildren();
        if (!repo || !name) return;
        const values = await request("/repositories/"+repo.id+"/commits?branch="+encodeURIComponent(name));
        if (repo === selectedRepo && name === branch.value) commits.replaceChildren(...values.map(v => new Option(v,v)));
    }
    branch.onchange = () => { sha.value = ""; suggestCommits().catch(report); };
    async function analyze(repo,options) {
        const base = "/repositories/"+repo.id;
        const job = await request(base+"/analyze","POST",options);
        submit.hidden = advanced.hidden = selection.hidden = true;
        const row = repositoryRow(repo);
        Array.from(list.children).find(item => item.dataset.id === repo.id)?.remove();
        list.prepend(row);
        applyFilter();
        await trackJob(tracker,base,job.id,repo.owner+"/"+repo.name);
    }
    form(submit, async data => {
        resetSelection();
        const loadRevision = revision;
        const repo = await request("/repositories","POST",data);
        if (loadRevision !== revision) return;
        if (advanced.getAttribute("aria-pressed") === "false") {
            await analyze(repo,{branch:repo.default_branch});
            return;
        }
        selectedRepo = repo;
        branch.value = repo.default_branch;
        sha.value = "";
        selection.querySelector("h3").textContent = repo.owner+"/"+repo.name+" · "+repo.visibility;
        selection.hidden = false;
        const values = await request("/repositories/"+repo.id+"/branches");
        if (loadRevision !== revision) return;
        branches.replaceChildren(...values.map(v => new Option(v,v)));
        await suggestCommits();
    });
    form(selection, data => analyze(selectedRepo,{branch:data.branch,commit_sha:data.sha || null}));
    const list = element("ul","");
    list.className = "repo-list";
    const empty = element("p","Analyzed repositories will appear here.");
    empty.hidden = true;
    library.append(list,empty);
    const repositoryRow = repositoryCard;
    const filter = element("input","");
    filter.type = "search";
    filter.placeholder = "Filter repositories...";
    filter.setAttribute("aria-label","Filter repositories");
    empty.setAttribute("role","status");
    let offset = 0;
    let hasMore = true;
    let pendingPage;
    function applyFilter() {
        const term = filter.value.trim().toLowerCase();
        let matches = 0;
        for (const row of list.children) {
            row.hidden = !row.querySelector("a").textContent.toLowerCase().includes(term);
            if (!row.hidden) matches++;
        }
        empty.hidden = matches > 0;
        empty.textContent = hasMore ? "Loading repositories…" : term ? "No matching repositories." : "Analyzed repositories will appear here.";
    }
    async function loadPage() {
        const repos = await request("/repositories?offset="+offset);
        for (const repo of repos) {
            if (!Array.from(list.children).some(item => item.dataset.id === repo.id)) list.append(repositoryRow(repo));
        }
        offset += repos.length;
        hasMore = repos.length === 50;
        next.hidden = !hasMore;
        applyFilter();
    }
    function more() {
        if (!pendingPage) pendingPage = loadPage().finally(() => { pendingPage = null; });
        return pendingPage;
    }
    const next = button("Load more",more);
    next.hidden = true;
    filter.oninput = async () => {
        applyFilter();
        try {
            while (filter.value.trim() && hasMore) await more();
        } catch (error) { report(error); }
    };
    library.append(next);
    libraryHead.append(filter);
    await more();
}
function appendCitation(node, cite, showSource) {
    const ref = link(cite.file_path+" · lines "+cite.start_line+"–"+cite.end_line,cite.url);
    ref.target = "_blank";
    ref.rel = "noopener noreferrer";
    const inspect = element("button","View code");
    inspect.className = "secondary";
    inspect.onclick = () => showSource(cite,inspect);
    node.append(element("pre",cite.text),inspect,ref);
}

async function readAnswer(response, onCitation) {
    const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
    let buffer = "";
    try {
        while (true) {
            const {value, done} = await reader.read();
            if (done) throw new Error("Answer interrupted. Reload to check saved history.");
            buffer += value;
            let end;
            while ((end = buffer.indexOf("\n")) >= 0) {
                const event = JSON.parse(buffer.slice(0, end));
                buffer = buffer.slice(end + 1);
                if (event.type === "error") throw new Error(event.message);
                if (event.type === "citation") onCitation(event.citation);
                if (event.type === "done") return event.turn;
            }
        }
    } finally { await reader.cancel(); }
}

async function sourceSearch(base, versionId, filePath = null, initialQuestion = "") {
    const panel = element("div","");
    panel.className = "chat-layout";
    const conversation = element("div","");
    const pane = element("dialog","");
    pane.className = "citation-pane";
    pane.setAttribute("aria-label","Cited source");
    const close = element("button","Back to answer");
    close.onclick = () => pane.close();
    const heading = element("h3","");
    const commit = element("small","");
    const excerpt = element("div","");
    excerpt.className = "cited-lines";
    const explorer = link("Open full file","#");
    pane.append(close,heading,commit,excerpt,explorer);
    panel.append(conversation,pane);
    let opener;
    pane.onclose = () => {
        (opener?.isConnected ? opener : input).focus();
    };
    function showSource(cite,trigger) {
        opener = trigger;
        heading.textContent = cite.file_path;
        commit.textContent = cite.commit_sha.slice(0,12)+" · lines "+cite.start_line+"–"+cite.end_line;
        excerpt.replaceChildren(...cite.text.split("\n").map((line,i) => {
            const row = element("div","");
            row.append(element("span",String(cite.start_line+i)),element("code",line));
            return row;
        }));
        explorer.href = base+"?"+new URLSearchParams({version:versionId,file:cite.file_path,line:cite.start_line})+"#Code%20Explorer";
        if (!pane.open) {
            if (matchMedia("(max-width: 700px)").matches) pane.showModal();
            else pane.show();
        }
        close.focus();
    }
    const formNode = element("form","");
    const label = element("label","Question about this commit");
    const input = element("input","");
    input.name = "question";
    input.value = initialQuestion;
    input.required = true;
    input.maxLength = 1200;
    label.append(input);
    const search = element("button","Search source");
    const ask = element("button","Ask Ollama");
    search.className = "secondary";
    formNode.append(label,ask,search);
    const result = element("div","");
    result.setAttribute("aria-live","polite");
    const turns = element("div","");
    let latest;
    let oldest;
    function renderTurn(turn) {
        const entry = element("article","");
        entry.append(element("h3",turn.question));
        if (!turn.citations.length) entry.append(element("p",turn.answer));
        for (const cite of turn.citations) appendCitation(entry,cite,showSource);
        return entry;
    }
    async function loadHistory() {
        const page = await request(base+"/chat/history?version_id="+versionId+(oldest ? "&before="+oldest : ""));
        if (!latest && page.length) latest = page.at(-1).turn_id;
        if (page.length) oldest = page[0].turn_id;
        turns.prepend(...page.map(renderTurn));
        earlier.hidden = page.length < 30;
    }
    const earlier = button("Load earlier questions",loadHistory);
    earlier.hidden = true;
    conversation.append(formNode,result,earlier,turns);
    const suggestions = element("datalist","");
    suggestions.id = "repository-questions";
    for (const question of ["Explain this project's complete architecture","Where is authentication implemented?",
            "How does the frontend talk to the backend?","Which database does this project use?",
            "Find potential security problems","Explain this function","How can I run this project locally?"]) {
        suggestions.append(new Option(question,question));
    }
    input.setAttribute("list",suggestions.id);
    panel.append(suggestions);
    const selectedTurn = new URLSearchParams(location.search).get("turn");
    if (selectedTurn && base === location.pathname) {
        const saved = await request(base+"/chat/history?"+new URLSearchParams({version_id:versionId,turn_id:selectedTurn}));
        if (saved.length) {
            latest = saved[0].turn_id;
            turns.append(renderTurn(saved[0]));
            conversation.prepend(turns);
        } else result.textContent = "This saved question is unavailable.";
    } else await loadHistory();
    formNode.onsubmit = async event => {
        event.preventDefault();
        const answer = event.submitter === ask;
        search.disabled = ask.disabled = true;
        result.textContent = answer ? "Checking source evidence…" : "Searching this commit…";
        try {
            const payload = {version_id:versionId, question:input.value};
            if (filePath) payload.file_path = filePath;
            if (answer) {
                if (latest) payload.follow_up_to = latest;
                const response = await request(base+"/chat/stream","POST",payload);
                const partial = element("div","");
                result.replaceChildren(element("p","Checking source evidence…"),partial);
                const turn = await readAnswer(response,cite => appendCitation(partial,cite,showSource));
                turns.append(renderTurn(turn));
                latest = turn.turn_id;
                input.value = "";
                result.replaceChildren();
            } else {
                const data = await request(base+"/search","POST",payload);
                result.replaceChildren();
                if (!data.citations.length) result.textContent = data.answer;
                for (const cite of data.citations) appendCitation(result,cite,showSource);
            }
        } catch (error) { result.textContent = error.message; }
        finally { search.disabled = ask.disabled = false; }
    };
    return panel;
}
function searchPage() {
    title("Search", "Discover repositories");
    template("project-search");
    const search = view.querySelector("form");
    const input = search.elements.q;
    const status = view.querySelector(".project-search-status");
    const results = view.querySelector(".project-results");
    const recentList = view.querySelector(".search-history");
    const historyMessage = view.querySelector(".history-message");
    const stars = new Intl.NumberFormat();
    let busy = false;
    let historyUpdated = false;

    function showHistory(queries) {
        historyMessage.textContent = queries.length ? "" : "Your searches will appear here.";
        historyMessage.hidden = queries.length > 0;
        recentList.replaceChildren(...queries.map(query => {
            const row = element("li","");
            const repeat = link(query,"/search?"+new URLSearchParams({q:query}));
            row.append(repeat);
            return row;
        }));
    }
    request("/search/history").then(queries => {
        if (!historyUpdated) showHistory(queries);
    }).catch(() => {
        if (!historyUpdated) historyMessage.textContent = "Recent searches could not be loaded.";
    });

    function setBusy(value) {
        busy = value;
        for (const control of view.querySelectorAll("button")) control.disabled = value;
        input.readOnly = value;
    }
    async function startAnalysis(project) {
        if (busy) return;
        setBusy(true);
        note.textContent = "";
        status.textContent = "Starting analysis for "+project.name+"…";
        try {
            const repo = await request("/repositories","POST",{url:project.url});
            const base = "/repositories/"+repo.id;
            const job = await request(base+"/analyze","POST",{branch:repo.default_branch});
            location.assign(base+"/analyzing?job="+encodeURIComponent(job.id));
        } catch (error) {
            status.textContent = "";
            report(error);
            setBusy(false);
        }
    }
    function resultRow(project) {
        const row = element("li","");
        const info = element("div","");
        const name = element("button",project.name);
        name.type = "button";
        name.onclick = () => startAnalysis(project);
        name.setAttribute("aria-label","Start analysis of "+project.name);
        const heading = element("h2","");
        heading.append(name);
        info.append(heading);
        if (project.description) info.append(element("p",project.description));
        const counts = stars.format(project.stars)+(project.stars === 1 ? " star" : " stars");
        const metadata = [project.language,counts];
        if (project.pushed_at) metadata.push("Last push "+new Date(project.pushed_at).toLocaleDateString());
        const detail = element("small",metadata.filter(Boolean).join(" · "));
        detail.append(" · ",link("View on GitHub",project.url));
        info.append(detail);
        const analyze = element("button","Analyze repository");
        analyze.setAttribute("aria-label","Analyze "+project.name);
        analyze.onclick = () => startAnalysis(project);
        row.append(info,analyze);
        return row;
    }
    search.onsubmit = async event => {
        event.preventDefault();
        if (busy) return;
        const query = input.value.trim();
        if (!query) {
            input.setCustomValidity("Enter a project name or a few keywords.");
            input.reportValidity();
            return;
        }
        setBusy(true);
        note.textContent = "";
        results.replaceChildren();
        status.textContent = "Searching GitHub…";
        const params = new URLSearchParams({q:query});
        history.replaceState(null,"",path+"?"+params);
        try {
            const {items,incomplete,recent_searches} = await request("/search/repositories?"+params);
            results.replaceChildren(...items.map(resultRow));
            historyUpdated = true;
            showHistory(recent_searches);
            const count = items.length;
            status.textContent = count
                ? count+(count === 1 ? " repository" : " repositories")+" · Best match first"
                : "No matching repositories. Try a broader project name or fewer keywords.";
            if (incomplete) status.textContent += " GitHub returned partial results.";
        } catch (error) {
            status.textContent = "";
            report(error);
        } finally {
            setBusy(false);
        }
    };
    input.oninput = () => input.setCustomValidity("");
    window.addEventListener("pageshow",event => {
        if (event.persisted) {
            setBusy(false);
            if (results.childElementCount) status.textContent = "Best match first";
        }
    });
    const initial = new URLSearchParams(location.search).get("q");
    if (initial) {
        input.value = initial;
        search.requestSubmit();
    }
}
async function progressPage() {
    const id = path.split("/")[2];
    const base = "/repositories/"+id;
    const repo = await request(base);
    title(repo.owner+"/"+repo.name, "Analysis history");
    const jobs = await request(base+"/analysis");
    const selected = new URLSearchParams(location.search).get("job") || jobs[0]?.id;
    if (!selected) { view.append(element("p","No ingestion jobs yet."),link("Start ingestion","/analyze")); return; }
    const tracker = element("div","");
    const historyPanel = element("section","");
    historyPanel.className = "panel";
    historyPanel.append(element("h2","Analysis history"));
    view.append(tracker,historyPanel);
    const historyList = element("ul","");
    historyList.className = "job-list";
    for (const job of jobs) {
        const li = element("li","");
        const row = link("",path+"?job="+job.id);
        const state = element("span",job.status);
        state.className = "badge"+(job.status === "failed" ? " err" : job.status === "completed" ? "" : " warn");
        row.append(element("span",job.branch+" · "+job.commit_sha.slice(0,12)),state);
        if (job.id === selected) row.setAttribute("aria-current","true");
        li.append(row);
        historyList.append(li);
    }
    historyPanel.append(historyList);
    await trackJob(tracker,base,selected,repo.owner+"/"+repo.name,true);
}
async function trackJob(host,base,id,name,showChat = false) {
    const heading = element("h3",name);
    const stage = element("p","Checking indexing progress…");
    stage.setAttribute("role","status");
    const meter = element("progress","");
    meter.setAttribute("aria-label","Indexing progress");
    const commit = element("small","");
    const actions = element("div","");
    host.className = "tracker";
    host.replaceChildren(heading,commit,stage,meter,actions);
    let actionState;
    async function sync() {
        if (!host.isConnected) return;
        try {
            const job = await request("/analysis-jobs/"+id);
            if (base !== "/repositories/"+job.repository_id) throw new Error("Job does not belong to this repository.");
            commit.textContent = job.branch+" · "+job.commit_sha.slice(0,12);
            const status = job.stage === "waiting_for_github" && job.retry_at
                ? "GitHub rate limit reached. Automatic retry after "+new Date(job.retry_at*1000).toLocaleTimeString()
                : job.stage.replaceAll("_"," ");
            const summary = status.charAt(0).toUpperCase()+status.slice(1)+
                (job.total ? " · "+job.processed+" / "+job.total+" files checked" : "")+
                (job.error ? " · "+job.error : "");
            if (stage.textContent !== summary) stage.textContent = summary;
            host.dataset.state = job.status;
            const active = ["queued","running"].includes(job.status);
            meter.hidden = !active && job.status !== "completed";
            meter.max = job.total || 1;
            if (job.status === "completed") meter.value = meter.max;
            else if (job.total) meter.value = job.processed;
            else meter.removeAttribute("value");
            if (active) {
                if (actionState !== "active") actions.replaceChildren(button("Cancel ingestion",() => request("/analysis-jobs/"+id+"/cancel","POST")));
                actionState = "active";
                setTimeout(sync,1500);
            } else if (job.status === "completed") {
                const open = link("Open workspace",base+"?version="+job.version_id);
                open.className = "primary-link";
                actions.replaceChildren(open);
                if (!showChat) actions.append(link("Analyze another repository","/analyze"));
                if (showChat) actions.append(await sourceSearch(base,job.version_id));
            } else {
                actions.replaceChildren(button("Retry this commit",async () => {
                    const next = await request("/analysis-jobs/"+id+"/retry","POST");
                    if (showChat) location.assign(base+"/analyzing?job="+next.id);
                    else await trackJob(host,base,next.id,name);
                }),link("Choose another repository","/analyze"));
            }
        } catch (error) {
            host.dataset.state = "failed";
            stage.textContent = error.message;
            actionState = null;
            actions.replaceChildren(button("Refresh progress",async () => { actions.replaceChildren(); await sync(); }));
        }
    }
    await sync();
}
async function main() {
    const isPublic = ["/","/login","/register","/forgot-password"].includes(path);
    document.body.classList.toggle("public", isPublic);
    document.body.classList.toggle("account-page",["/login","/register","/forgot-password"].includes(path));
    if (isPublic) nav.append(navLink("Open workspace","/dashboard","dashboard"),navLink("Sign in","/login","profile"),navLink("Create account","/register","home"));
    if (path === "/forgot-password") return recovery();
    if (["/login","/register"].includes(path)) return authPage();
    if (path === "/") {
        document.body.classList.add("landing");
        title("Investigate a codebase");
        const intro = element("div","");
        intro.className = "landing-intro";
        const tag = element("div","Code intelligence for GitHub");
        tag.className = "section-label";
        intro.append(tag,element("h2","Investigate a codebase"),
            element("p","Trace a question from a GitHub repository to the exact source lines behind the answer: architecture, security, dependencies and documentation in one workspace."));
        view.append(intro,document.getElementById("sample-walkthrough").content.cloneNode(true));
        const submit = element("form","");
        const label = element("label","GitHub repository URL");
        const url = element("input",""); url.type="url"; url.required=true; url.placeholder="https://github.com/owner/repository";
        label.append(url); submit.append(label,element("button","Analyze repository"));
        submit.onsubmit=event=>{event.preventDefault();sessionStorage.setItem("repolens.submission",url.value);location.assign("/analyze")};
        intro.append(submit);
        return;
    }
    try { await refresh(); } catch (error) {
        if (error.message === "Session expired.") {
            location.replace("/login");
            return;
        }
        throw error;
    }
    document.querySelector(".brand").href = "/dashboard";
    const signOut = button("",async () => { await request("/auth/logout","POST"); token = null; location.assign("/login"); });
    signOut.append(icon("signout"),element("span","Sign out"));
    const section = element("div","Workspace");
    section.className = "nav-section";
    const tools = element("div","Account");
    tools.className = "nav-section";
    nav.append(navLink("Dashboard","/dashboard","dashboard"),section,navLink("Analyze","/analyze","analyze"),navLink("Search","/search","search"),
        navLink("Compare","/compare","compare"),tools,navLink("Profile","/profile","profile"),signOut);
    for (const item of nav.querySelectorAll("a")) {
        if (item.pathname === path || (item.pathname === "/analyze" && path.startsWith("/repositories/"))) item.setAttribute("aria-current","page");
    }
    document.body.classList.toggle("workspace-page", ["/dashboard","/analyze","/search"].includes(path));
    if (path === "/dashboard") return dashboard();
    if (path === "/analyze") return analyzePage();
    if (path === "/search") return searchPage();
    if (path === "/profile") {
        const me = await request("/auth/me");
        title("Your profile", "Account");
        const card = element("section","");
        card.className = "profile-card";
        const emailRow = element("div","");
        emailRow.className = "profile-row";
        emailRow.append(element("strong","Email"),element("span",me.email));
        const githubRow = element("div","");
        githubRow.className = "profile-row";
        const state = element("span",me.github_connected ? "Connected" : "Not connected");
        state.className = "badge"+(me.github_connected ? "" : " warn");
        githubRow.append(element("strong","GitHub"),state);
        card.append(element("h2","Account"),emailRow,githubRow,
            element("p","Private repository access requests GitHub’s repo scope. RepoLens reads metadata and source files only."),
            button(me.github_connected ? "Disconnect GitHub" : "Connect GitHub",async () => {
                if (me.github_connected) { await request("/auth/github","DELETE"); location.reload(); }
                else location.assign((await request("/auth/github/start","POST")).url);
            }));
        view.append(card);
        return;
    }
    if (path === "/compare" || /^\/repositories\/[^/]+$/.test(path)) {
        const {mount} = await import("/workspace-assets/studio.js");
        return mount(view,{request,sourceSearch,title});
    }
    return progressPage();
}
main().catch(report);
