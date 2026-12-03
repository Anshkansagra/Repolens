"use strict";
const view = document.querySelector("#view");
const note = document.querySelector("#status");
const nav = document.querySelector("#nav");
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
function report(error) { note.textContent = error.message; }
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
        note.textContent = "";
        const submit = node.querySelector("button");
        submit.disabled = true;
        try { await action(Object.fromEntries(new FormData(node))); } catch (error) { report(error); }
        finally { submit.disabled = false; }
    };
}
function title(label) { document.querySelector("h1").textContent = label; document.title = label + " · RepoLens AI"; }
function authPage() {
    const register = path === "/register";
    title(register ? "Create your account" : "Sign in");
    template("auth");
    const f = view.querySelector("form");
    f.password.autocomplete = register ? "new-password" : "current-password";
    f.password.minLength = register ? 12 : 1;
    f.querySelector("button").textContent = register ? "Create account" : "Sign in";
    form(f, async data => {
        await request(register ? "/auth/register" : "/auth/login","POST",data);
        location.assign(sessionStorage.getItem("repolens.submission")?"/analyze":"/dashboard");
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
    document.body.classList.add("investigations");
    title("Investigations");
    const recent = element("div","");
    view.append(recent);
    const importBox = element("div","");
    importBox.className = "import-box";
    const submit = element("form","");
    const label = element("label","GitHub repository URL");
    const url = element("input","");
    url.type = "url";
    url.name = "url";
    url.required = true;
    url.placeholder = "https://github.com/owner/repository";
    label.append(url);
    submit.append(label,element("button","Analyze repository"));
    const advanced = link("Choose a branch or commit","/analyze");
    const tracker = element("div","");
    importBox.append(submit,advanced,tracker);
    view.append(importBox,element("h2","Recent repositories"));
    form(submit, async data => {
        tracker.replaceChildren();
        const repo = await request("/repositories","POST",data);
        const base = "/repositories/"+repo.id;
        const job = await request(base+"/analyze","POST",{branch:repo.default_branch});
        submit.hidden = advanced.hidden = true;
        const row = repositoryRow(repo);
        Array.from(list.children).find(item => item.dataset.id === repo.id)?.remove();
        list.prepend(row);
        empty.hidden = true;
        await trackJob(tracker,base,job.id,repo.owner+"/"+repo.name);
    });
    const list = element("ul","");
    list.className = "repo-list";
    const empty = element("p","Analyzed repositories will appear here.");
    empty.hidden = true;
    view.append(list,empty);
    function repositoryRow(repo) {
        const item = element("li","");
        item.dataset.id = repo.id;
        const base = "/repositories/"+repo.id;
        const name = link(repo.owner+"/"+repo.name,base);
        const meta = element("small",repo.default_branch+" · "+repo.visibility);
        item.append(name,meta,link("Analysis history",base+"/analyzing"));
        return item;
    }
    let offset = 0;
    async function more() {
        const repos = await request("/repositories?offset="+offset);
        empty.hidden = Boolean(list.children.length || repos.length);
        for (const repo of repos) {
            if (!Array.from(list.children).some(item => item.dataset.id === repo.id)) list.append(repositoryRow(repo));
        }
        offset += repos.length;
        next.hidden = repos.length < 50;
    }
    const next = button("Load more",more);
    view.append(next);
    async function loadInvestigations() {
        const rows = await request("/investigations");
        if (!rows.length) {
            importBox.prepend(element("h2","Analyze a repository"));
            const example = element("details","");
            example.append(element("summary","Try a sample walkthrough"),element("h3","What greeting is in octocat/Hello-World?"),
                element("p","The README opens with this greeting."),element("small","README · line 1 · 7fd1a60"),element("pre","Hello World!"));
            importBox.after(example);
            return;
        }
        function resume(row, label) {
            const params = new URLSearchParams({version:row.version_id,turn:row.turn_id});
            return link(label,"/repositories/"+row.repository_id+"?"+params+"#AI%20Chat");
        }
        const first = rows[0];
        const hero = element("section","");
        hero.className = "investigation-hero";
        const info = element("div","");
        const action = resume(first,"Continue");
        action.className = "primary-link";
        info.append(element("small",first.repository+" · "+first.commit_sha.slice(0,8)),element("h2",first.question),action);
        hero.append(info);
        if (first.file) {
            const snippet = element("div","");
            snippet.className = "excerpt";
            snippet.append(element("small",first.file),element("pre",first.excerpt));
            hero.append(snippet);
        }
        recent.append(hero);
        if (rows.length > 1) {
            const list = element("ul","");
            list.className = "repo-list";
            for (const row of rows.slice(1)) {
                const item = element("li","");
                item.append(resume(row,row.question),element("small",row.repository+" · "+(row.file || row.commit_sha.slice(0,8))));
                list.append(item);
            }
            recent.append(element("h2","Recent investigations"),list);
        }
        const add = element("details","");
        add.className = "add-repository";
        importBox.before(add);
        add.append(element("summary","Analyze another repository"),importBox);
    }
    await Promise.all([more(),loadInvestigations().catch(report)]);
}
async function submitPage() {
    title("Analyze a repository");
    template("submission");
    const pending=sessionStorage.getItem("repolens.submission");
    if(pending){view.querySelector("#lookup [name=url]").value=pending;sessionStorage.removeItem("repolens.submission")}
    const select = view.querySelector("#selection");
    let repo;
    async function suggestions(list, url) {
        const values = await request(url);
        view.querySelector(list).replaceChildren(...values.map(v => new Option(v,v)));
    }
    async function loadCommits() {
        await suggestions("#commits","/repositories/"+repo.id+"/commits?branch="+encodeURIComponent(select.branch.value));
    }
    select.branch.onchange = () => { select.sha.value = ""; loadCommits().catch(report); };
    form(view.querySelector("#lookup"), async data => {
        select.hidden = true;
        repo = await request("/repositories","POST",data);
        view.querySelector("#identity").textContent = repo.owner+"/"+repo.name+" · "+repo.visibility;
        select.branch.value = repo.default_branch;
        select.sha.value = "";
        await suggestions("#branches","/repositories/"+repo.id+"/branches");
        await loadCommits();
        select.hidden = false;
    });
    form(select, async data => {
        const job = await request("/repositories/"+repo.id+"/analyze","POST",{branch:data.branch,commit_sha:data.sha || null});
        location.assign("/repositories/"+repo.id+"/analyzing?job="+job.id);
    });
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
async function progressPage() {
    const id = path.split("/")[2];
    const base = "/repositories/"+id;
    const repo = await request(base);
    title(repo.owner+"/"+repo.name);
    const jobs = await request(base+"/analysis");
    const selected = new URLSearchParams(location.search).get("job") || jobs[0]?.id;
    if (!selected) { view.append(element("p","No ingestion jobs yet."),link("Start ingestion","/analyze")); return; }
    const tracker = element("div","");
    view.append(tracker,element("h2","Analysis history"));
    const historyList = element("ul","");
    for (const job of jobs) {
        const li = element("li","");
        li.append(link(job.branch+" · "+job.commit_sha.slice(0,12)+" · "+job.status,path+"?job="+job.id));
        historyList.append(li);
    }
    view.append(historyList);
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
            const status = job.stage.replaceAll("_"," ");
            const summary = status.charAt(0).toUpperCase()+status.slice(1)+
                (job.total ? " · "+job.processed+" / "+job.total+" files checked" : "")+
                (job.error ? " · "+job.error : "");
            if (stage.textContent !== summary) stage.textContent = summary;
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
                if (!showChat) actions.append(link("Analyze another repository","/dashboard"));
                if (showChat) actions.append(await sourceSearch(base,job.version_id));
            } else {
                actions.replaceChildren(button("Retry this commit",async () => {
                    const next = await request(base+"/analyze","POST",{branch:job.branch,commit_sha:job.commit_sha});
                    if (showChat) location.assign(base+"/analyzing?job="+next.id);
                    else await trackJob(host,base,next.id,name);
                }),link("Choose another repository","/dashboard"));
            }
        } catch (error) {
            stage.textContent = error.message;
            actionState = null;
            actions.replaceChildren(button("Refresh progress",async () => { actions.replaceChildren(); await sync(); }));
        }
    }
    await sync();
}
async function main() {
    if (path === "/forgot-password") return recovery();
    if (["/login","/register"].includes(path)) return authPage();
    if (path === "/") {
        title("Understand any codebase. Without reading every line.");
        view.append(element("p","Import a GitHub repository and track its source at a specific commit."),
                    link("Open workspace","/dashboard")," · ",link("Create account","/register"));
        const submit = element("form","");
        const label = element("label","GitHub repository URL");
        const url = element("input",""); url.type="url"; url.required=true; url.placeholder="https://github.com/owner/repository";
        label.append(url); submit.append(label,element("button","Analyze repository"));
        submit.onsubmit=event=>{event.preventDefault();sessionStorage.setItem("repolens.submission",url.value);location.assign("/analyze")};
        view.prepend(submit);
        for (const [heading,text] of [
            ["How it works","Select a GitHub commit, index its source, then browse the architecture or ask a question with line-level citations."],
            ["Security and privacy","Private snapshots require GitHub authorization. RepoLens checks repository access before displaying stored source."],
            ["Which languages can I explore?","Open any stored text file. Python, JavaScript and TypeScript have syntax-aware symbol and import analysis."]
        ]) { view.append(element("h2",heading),element("p",text)); }
        return;
    }
    try { await refresh(); } catch (error) {
        if (error.message === "Session expired.") { location.replace("/login"); return; }
        throw error;
    }
    nav.append(link("Dashboard","/dashboard"),link("Compare","/compare"),link("Analyze","/analyze"),link("Profile","/profile"),
        button("Sign out",async () => { await request("/auth/logout","POST"); token = null; location.assign("/login"); }));
    for (const item of nav.querySelectorAll("a")) {
        if (item.pathname === path) item.setAttribute("aria-current","page");
    }
    if (path === "/dashboard") return dashboard();
    if (path === "/analyze") return submitPage();
    if (path === "/profile") {
        const me = await request("/auth/me");
        title("Your profile");
        view.append(element("p",me.email),element("p","GitHub · "+(me.github_connected ? "connected" : "disconnected")),
                    element("p","Private repository access requests GitHub’s repo scope. RepoLens reads metadata and source files."));
        view.append(button(me.github_connected ? "Disconnect GitHub" : "Connect GitHub",async () => {
            if (me.github_connected) { await request("/auth/github","DELETE"); location.reload(); }
            else location.assign((await request("/auth/github/start","POST")).url);
        }));
        return;
    }
    if (path === "/compare" || /^\/repositories\/[^/]+$/.test(path)) {
        const {mount} = await import("/workspace-assets/studio.js");
        return mount(view,{request,sourceSearch,title});
    }
    return progressPage();
}
main().catch(report);
