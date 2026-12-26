// The page of Ads Agent. No libraries and nothing from outside: it draws what /api/state says.
// Everything is put in as text, never as HTML, so no name from an account can turn into code.

const KEY = "ads-agent-key";
const BACK = "ads-agent-back";
const STEPS = ["Your key from Google", "Sign in", "Check", "Your shop", "First report"];
const GROUPS = { fix: "Fix this first", look: "Worth a look", idea: "Ideas" };
const OPEN_CHANGES = 3; // older ones are folded
const AMOUNT = /^\$?\d[\d.,]*( of 10| [A-Z]{3})?$/;

const main = document.querySelector("main");
const menu = document.querySelector("#menu");
const alertBox = document.querySelector("#alert");
const statusLine = document.querySelector("#status");
const quit = document.querySelector("#quit");

let state; // the program's last answer
let view = ""; // which view is on the page
let step = ""; // and which step of it
let turn = 0;
let timer;
let wantsKey = false; // "Use another key" was pressed

// ---------------------------------------------------------- the program

class Stopped extends Error {}

async function api(path, body) {
  let response;
  try {
    response = await fetch(`/api/${path}`, {
      method: body ? "POST" : "GET",
      headers: { "X-Ads-Agent-Key": sessionStorage.getItem(KEY) ?? "" },
      body: body && JSON.stringify(body),
    });
  } catch {
    throw new Stopped();
  }
  const answer = await response.json();
  if (response.ok) return answer;
  throw Object.assign(new Error(answer.error), { field: answer.field });
}

async function refresh() {
  state = await api("state");
  await draw();
}

/** Run what a button does: once at a time, and with a problem shown on the page. */
async function attempt(control, work) {
  control.disabled = true;
  say();
  try {
    await work();
  } catch (error) {
    fail(error);
  } finally {
    control.disabled = false;
  }
}

function fail(error) {
  if (error instanceof Stopped) {
    finish(
      "Ads Agent isn't running",
      "Its start window was closed. Start it again the same way as before: a new page opens, and you can close this one.",
    );
  } else if (state) {
    say(error.message, error.fix);
  } else {
    main.replaceChildren(card(el("h1", {}, "This page is out of date"), p(error.message)));
  }
}

function finish(title, text) {
  clearTimeout(timer);
  menu.hidden = quit.hidden = true;
  say();
  main.replaceChildren(card(el("h1", { tabindex: -1 }, title), p(text)));
  main.querySelector("h1").focus();
  document.title = `${title} | Ads Agent`;
}

function say(text, fix) {
  const box = text && el("div", { class: "problem" }, p(el("strong", {}, "That didn't work. "), text));
  if (fix === "connect") box.append(p(link("connect", "Open the connection")));
  alertBox.replaceChildren(...(box ? [box] : []));
  if (box) box.scrollIntoView({ block: "nearest" });
}

// --------------------------------------------------------------- drawing

function el(tag, props, ...children) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(props ?? {})) {
    if (value === undefined || value === null || value === false) continue;
    if (name.startsWith("on")) node.addEventListener(name.slice(2), value);
    else node.setAttribute(name, value === true ? "" : value);
  }
  node.append(...children.flat(Infinity).filter((child) => child || child === 0));
  return node;
}

const p = (...text) => el("p", {}, ...text);
const card = (...parts) => el("section", { class: "card" }, ...parts);
const row = (...parts) => el("div", { class: "row" }, ...parts);
const stack = (...parts) => el("div", { class: "stack" }, ...parts);
const more = (title, ...parts) => el("details", {}, el("summary", {}, title), ...parts);

/** A command to type, with a button that copies it. The note after it is also read out loud. */
function terminal(text, what) {
  const note = el("span", { role: "status", class: "muted small" });
  let clear;
  const copy = async () => {
    clearTimeout(clear);
    note.replaceChildren(); // so a second "Copied" is read out too
    note.textContent = await navigator.clipboard.writeText(text).then(
      () => "Copied",
      () => "That didn't work. Please select the text and copy it.",
    );
    clear = setTimeout(() => note.replaceChildren(), 5000);
  };
  const hidden = el("span", { class: "visually-hidden" }, ` the command to ${what}`);
  const button = el("button", { type: "button", class: "second", onclick: copy }, "Copy", hidden);
  return el("div", { class: "command" }, el("code", {}, text), button, note);
}

const link = (to, text, kind) => el("a", { href: `#/${to}`, class: kind }, text);
const ticks = (items, kind = "") =>
  el("ul", { class: `ticks ${kind}`, role: "list" }, items.map((item) => el("li", {}, item)));

const button = (text, work, kind) =>
  el(
    "button",
    { type: "button", class: kind, onclick: (event) => attempt(event.currentTarget, work) },
    text,
  );

const outside = (url, text, kind) =>
  el(
    "a",
    { href: url, class: kind, target: "_blank", rel: "noreferrer" },
    text,
    el("span", { class: "visually-hidden" }, " (opens in a new tab)"),
  );

function waiting(note) {
  return stack(
    el("p", { id: "waiting" }, `${state.busy.text}…`),
    el("progress", { "aria-labelledby": "waiting" }),
    note && el("p", { class: "muted small" }, note),
  );
}

function home() {
  const { google, busy, report } = state;
  if (busy && busy.job !== "report" && busy.job !== "suggest") return "connect";
  if (report || busy) return "report";
  return google.key ? "connect" : "welcome";
}

function wanted() {
  const name = location.hash.slice(2);
  if (location.hash.startsWith("#/") && Object.hasOwn(VIEWS, name)) return name;
  return location.hash === "#content" && view ? view : home();
}

async function draw() {
  const mine = ++turn;
  const name = wanted();
  const drawn = await VIEWS[name]();
  if (mine !== turn) return; // something newer is being drawn
  main.replaceChildren(...drawn.parts.filter(Boolean));
  const heading = main.querySelector("h1");
  heading.id = "content";
  heading.tabIndex = -1;
  document.title = `${heading.textContent} | Ads Agent`;
  menu.hidden = !state.report; // the first setup goes step by step
  for (const entry of menu.children) {
    if (entry.hash === `#/${name}`) entry.setAttribute("aria-current", "page");
    else entry.removeAttribute("aria-current");
  }
  if (step && step !== drawn.step) {
    heading.focus({ preventScroll: true });
    scrollTo(0, 0);
  }
  [view, step] = [name, drawn.step];
  const { error } = state;
  const place = { sign_in: "connect", check: "connect" }[error?.job] ?? "report";
  if (error && place === name) say(error.text, name === "connect" ? null : error.fix);
  else say();
  later();
}

function later() {
  clearTimeout(timer);
  if (state.busy) timer = setTimeout(update, 1000);
}

/** While something runs: ask how far it is, and redraw only what is about it. */
async function update() {
  const before = JSON.stringify(state);
  try {
    state = await api("state");
    if (JSON.stringify(state) === before) return later();
    statusLine.textContent = state.busy?.text ?? (state.error ? "" : "Done");
    if (view === "connect" || view === "report") await draw();
    else later();
  } catch (error) {
    fail(error);
  }
}

// ------------------------------------------------------------- the views

const VIEWS = {
  welcome() {
    return {
      step: "welcome",
      parts: [
        stack(
          el("h1", {}, "See what your Google Ads really do"),
          el(
            "p",
            { class: "lead" },
            "Ads Agent reads your Google Ads and tells you in plain words what brings customers, what wastes money, and what to do about it.",
          ),
        ),
        row(
          link("connect", "Connect my Google Ads", "button"),
          link("example", "Look around with a made-up shop", "button second"),
        ),
        ticks([
          "It only reads. Nothing in your ads changes unless you say yes to that change.",
          "It runs on this computer. Your logins and numbers stay here.",
          "It is free, and Google asks for no card.",
        ]),
      ],
    };
  },

  async connect() {
    const { google } = state;
    if (!google.key || wantsKey) return keyStep();
    if (!google.signed_in) return signInStep();
    if (!google.checked && !state.busy && !state.error) {
      await api("check", {});
      state = await api("state");
    }
    return checkStep();
  },

  shop: shopStep,

  async report() {
    const { busy, google, report } = state;
    if (busy?.job === "report") {
      const box = card(el("h1", {}, "Making your report"), waiting("This takes a few seconds."));
      return { step: "report:working", parts: state.report ? [box] : setup(4, box) };
    }
    if (report) return showReport(await api(`report?id=${encodeURIComponent(report)}`));
    return {
      step: "report:none",
      parts: [
        card(
          el("h1", {}, "No report yet"),
          p(
            google.connected
              ? "Ads Agent reads the last four weeks and the four weeks before."
              : "Connect your Google Ads first.",
          ),
          row(
            google.connected
              ? button("Make my first report", makeReport)
              : link("connect", "Connect my Google Ads", "button"),
          ),
        ),
      ],
    };
  },

  async example() {
    return showReport(await api("report?id=example"));
  },
};

// ------------------------------------------------------------ connecting

/** One step of the first setup, with the list of all steps next to it. */
function setup(number, box) {
  if (state.report) return [box];
  const items = STEPS.map((name, i) =>
    el(
      "li",
      { "aria-current": i === number && "step" },
      el("span", { class: "short" }, `Step ${i + 1} of ${STEPS.length}: `),
      el("span", { class: "long" }, `${i + 1}. `),
      name,
      i < number && el("span", { class: "good" }, " ✓", el("span", { class: "visually-hidden" }, "done")),
    ),
  );
  const list = el("nav", { "aria-label": "Progress" }, el("ol", { class: "steps" }, items));
  return [el("div", { class: "setup" }, list, box)];
}

function keyStep() {
  const file = el("input", {
    type: "file",
    id: "key-file",
    accept: ".json,application/json",
    onchange: () => attempt(file, () => takeKey(file.files[0])),
  });
  const drop = el(
    "div",
    {
      class: "drop stack",
      ondragover: (event) => {
        event.preventDefault();
        drop.classList.add("over");
      },
      ondragleave: () => drop.classList.remove("over"),
      ondrop: (event) => {
        event.preventDefault();
        drop.classList.remove("over");
        attempt(file, () => takeKey(event.dataTransfer.files[0]));
      },
    },
    el("label", { for: "key-file" }, "Choose the file, or drop it here"),
    file,
  );
  return {
    step: "connect:key",
    parts: setup(
      0,
      card(
        el("h1", {}, "Get your own key from Google"),
        p("Google gives every shop its own key. It is free, and no card is needed."),
        el(
          "ol",
          { class: "how" },
          el(
            "li",
            {},
            p("Open Google's page. Sign in there with the login you use for Google Ads."),
            p(outside(state.google.key_page, "Open Google's page", "button")),
          ),
          el("li", {}, p("'Desktop app' is already chosen. Accept Google's terms and press 'Continue'.")),
          el("li", {}, p("Press 'Download JSON'. The file lands in your Downloads.")),
          el("li", {}, p("Come back here with that file."), drop),
        ),
        el(
          "p",
          { class: "muted small" },
          "The file is like the key to your shop: never send it to anyone. Ads Agent keeps its own copy on this computer, so you can delete the download afterwards.",
        ),
        more(
          "Google's page looks different?",
          p(
            "Google changes these pages now and then. The longer way is written down in the Ads Agent folder: docs, then google-cloud-setup.md.",
          ),
        ),
        state.google.key && row(button("Keep the key I have", () => otherKey(false), "second")),
      ),
    ),
  };
}

async function takeKey(file) {
  if (!file) return;
  await api("key", { text: file.size < 100_000 ? await file.text() : "" });
  wantsKey = false;
  await refresh();
}

function otherKey(wants = true) {
  wantsKey = wants;
  return draw();
}

async function signIn(service) {
  const { url } = await api("sign-in", service ? { service } : {});
  if (!url.startsWith("https://accounts.google.com/")) throw new Error("That isn't Google's page.");
  sessionStorage.setItem(BACK, "#/connect");
  location.assign(url);
}

const signInHelp = () =>
  more(
    "Google shows a warning or an error?",
    el(
      "dl",
      {},
      el("dt", {}, "Google says the app isn't verified"),
      el("dd", {}, "The app is your own key. Press 'Advanced', then 'Go to' and its name."),
      el("dt", {}, "Google says this login can't use it"),
      el(
        "dd",
        {},
        "A key only works for the login that made it. Go back and choose that one, or make a new key with the login you use for Google Ads.",
      ),
    ),
  );

function signInStep() {
  const { busy } = state;
  return {
    step: "connect:sign-in",
    parts: setup(
      1,
      card(
        el("h1", {}, "Sign in with Google"),
        p(
          "Choose the login you use for Google Ads. On Google's page, tick every box: without them Ads Agent can't see your numbers.",
        ),
        busy && waiting("When you are done on Google's page, it brings you back here."),
        row(
          button(busy ? "Open Google's page again" : "Sign in with Google", () => signIn()),
          button("Use another key", () => otherKey(), "quiet"),
        ),
        signInHelp(),
      ),
    ),
  };
}

function checkStep() {
  const { services, checked, ends, publish_page: publish } = state.google;
  if (state.busy && state.busy.job !== "report" && state.busy.job !== "suggest") {
    const again = state.busy.job === "sign_in" && button("Open Google's page again", () => signIn(), "second");
    return {
      step: "connect:checking",
      parts: setup(2, card(el("h1", {}, "Checking the connection"), waiting(), again && row(again))),
    };
  }
  if (!checked) {
    return {
      step: "connect:unchecked",
      parts: setup(2, card(el("h1", {}, "The check didn't finish"), row(button("Check again", check)))),
    };
  }
  const [ads, ...others] = services;
  const ready = ads.state === "ready";
  return {
    step: `connect:${ads.state}`,
    parts: setup(
      2,
      card(
        el("h1", {}, ready ? "Is this your shop?" : "One thing is missing"),
        connection(ads),
        others.map(connection),
        !ready &&
          others.some((other) => other.state === "ready") &&
          stack(
            el("h2", {}, "What works without Google Ads"),
            p("You can already find out what people search before they find your website. Type this in a terminal window:"),
            terminal(state.commands.keywords, "find keywords"),
          ),
        ends &&
          stack(
            el("h2", {}, "This sign-in ends in 7 days"),
            p(
              "Your Google project is still on 'Testing'. Press 'Publish app' on Google's page and sign in once more; then it stays.",
            ),
            row(outside(publish, "Open Google's page", "button second")),
          ),
        ready &&
          row(
            state.report
              ? link("report", "Yes, back to the report", "button")
              : link("shop", "Yes, next", "button"),
          ),
        more(
          ready ? "Not your shop?" : "Use another login?",
          stack(
            ready && ads.choices.length > 1 && pickOne(ads),
            p(
              "Is your Google Ads under another login? Sign in with that one. If Google refuses it, make a new key with that login first.",
            ),
            row(
              button("Sign in with another login", () => signIn(), "second"),
              button("Make a new key", () => otherKey(), "second"),
            ),
          ),
        ),
      ),
    ),
  };
}

async function check() {
  await api("check", {});
  await refresh();
}

function connection(look) {
  const { service, name, state: how, message, link: page, choices, chosen } = look;
  const title = (mark) => el("h2", {}, name, mark && el("span", { class: "good" }, " ✓"));
  if (how === "ready") {
    const picked = choices.find((choice) => choice.id === chosen);
    const list = service !== "ads" && choices.length > 1 && pickOne(look);
    return el(
      "div",
      { class: "stack service" },
      title(picked),
      picked && p(el("strong", {}, picked.label), picked.note && ` (${picked.note})`),
      list && picked ? more("Not this one?", list) : list,
    );
  }
  const kind = service === "ads" ? "" : "second";
  const again = button("Check again", check, page ? "second" : kind);
  // Google Ads first: until it works, one sign-in is for everything.
  const only = state.google.services[0].state === "ready" ? service : undefined;
  const fixes = {
    signed_out: [button("Sign in with Google", () => signIn(only), kind)],
    not_allowed: [button("Sign in again", () => signIn(only), kind)],
    nothing_here: page
      ? [outside(page, "Open Google's page", `button ${kind}`), again]
      : [button("Use another login", () => signIn(only), kind), again],
    switched_off: [outside(page, "Switch it on at Google", `button ${kind}`), again],
    needs_access: [outside(page, "Open Google's page", `button ${kind}`), again],
    no_answer: [again],
  };
  return el(
    "div",
    { class: "stack service" },
    title(),
    p(message),
    service !== "ads" && el("p", { class: "muted small" }, "The report works without this one."),
    row(...fixes[how]),
    more(`No ${name} of your own, or somebody else looks after it?`, cases(look.hint)),
  );
}

function pickOne({ service, choices, chosen }) {
  const form = el(
    "form",
    {
      onsubmit: (event) => {
        event.preventDefault();
        const id = new FormData(form).get(service);
        attempt(event.submitter, async () => {
          if (!id) throw new Error("Pick one first.");
          await api("choose", { service, id });
          await refresh();
        });
      },
    },
    el(
      "fieldset",
      {},
      el("legend", {}, "Which one is yours?"),
      choices.map(({ id, label, note }, i) =>
        el(
          "div",
          { class: "option" },
          el("input", {
            type: "radio",
            name: service,
            id: `${service}-${i}`,
            value: id,
            checked: id === chosen,
          }),
          el("label", { for: `${service}-${i}` }, note ? `${label} (${note})` : label),
        ),
      ),
    ),
    row(el("button", { type: "submit", class: "second" }, "Use this one")),
  );
  return form;
}

// ------------------------------------------------------------- your shop

function shopStep() {
  const { shop, report } = state;
  const form = el(
    "form",
    {
      novalidate: true,
      onsubmit: (event) => {
        event.preventDefault();
        attempt(event.submitter, () => saveShop(form));
      },
    },
    el(
      "fieldset",
      { "aria-describedby": "services-hint" },
      el("legend", {}, "What do you sell?"),
      hint("services", "Searches for something else get a note in the report."),
      el(
        "div",
        { class: "grid" },
        shop.choices.map(({ id, name }) =>
          el(
            "div",
            { class: "option" },
            el("input", {
              type: "checkbox",
              name: "services",
              id: `sells-${id}`,
              value: id,
              checked: shop.services.includes(id),
            }),
            el("label", { for: `sells-${id}` }, name),
          ),
        ),
      ),
    ),
    field("monthly_budget", "The most you want to spend on ads in a month", {
      hint: "Like 1500. The report warns you when your daily budgets add up to more.",
      inputmode: "decimal",
    }),
    field("lead_limit", "The most one new lead may cost you", {
      hint: "Like 120. A lead is someone who sends your quote form or calls. A keyword that costs twice as much without a lead gets a note.",
      inputmode: "decimal",
    }),
    field("protected", "Words that must never be blocked or paused", {
      hint: "Like your shop's name. Put a comma between them.",
    }),
    row(el("button", { type: "submit" }, report ? "Save" : "Save and make my first report")),
  );
  return {
    step: "shop",
    parts: setup(
      3,
      card(
        el("h1", {}, "About your shop"),
        p("These answers make the report fit your shop. Leave empty what you don't know yet; you can change it any time."),
        form,
      ),
    ),
  };
}

const hint = (name, text) => el("p", { id: `${name}-hint`, class: "muted small" }, text);

function field(name, label, { hint: text, ...props }) {
  const input = el("input", {
    type: "text",
    id: name,
    name,
    value: state.shop[name] ?? "",
    autocomplete: "off",
    "aria-describedby": `${name}-hint`,
    oninput: () => wrong(input),
    ...props,
  });
  return el("div", { class: "field" }, el("label", { for: name }, label), hint(name, text), input);
}

/** Show, or without a text remove, what is wrong with one answer. */
function wrong(input, text) {
  const { name, parentElement: box } = input;
  box.querySelector(".wrong")?.remove();
  if (text) box.append(el("p", { class: "wrong", id: `${name}-wrong` }, text));
  input.toggleAttribute("aria-invalid", false);
  if (text) input.setAttribute("aria-invalid", "true");
  input.setAttribute("aria-describedby", `${name}-hint${text ? ` ${name}-wrong` : ""}`);
}

async function saveShop(form) {
  const data = new FormData(form);
  try {
    await api("shop", { ...Object.fromEntries(data), services: data.getAll("services") });
  } catch (error) {
    const input = error.field && form.elements.namedItem(error.field);
    if (!(input instanceof HTMLInputElement)) throw error;
    wrong(input, error.message);
    input.focus();
    return;
  }
  if (state.google.connected && !state.report) return makeReport();
  statusLine.textContent = "Saved";
  await go(state.google.connected ? "report" : "connect");
}

// ------------------------------------------------------------ the report

async function makeReport() {
  await api("report", {});
  await go("report");
}

async function go(name) {
  history.pushState(null, "", `#/${name}`);
  await refresh();
}

function showReport(report) {
  const { example, cards, changes, numbers } = report;
  const explained = new Set();
  const explain = (words) =>
    Object.entries(words)
      .filter(([word]) => !explained.has(word) && explained.add(word))
      .map(([word, meaning]) =>
        el("p", { class: "muted small" }, el("strong", {}, `${capital(word)}: `), meaning),
      );
  const top = explain(report.words); // first, so that the cards below don't repeat it
  const group = (level) => {
    const found = cards.filter((item) => item.level === level);
    if (!found.length) return null;
    const about = (item) => [
      item.why && p(item.why),
      item.do && p(el("strong", {}, "What you can do: "), item.do),
      item.table && table(item.table, level === "fix", example),
      explain(item.words),
    ];
    return el(
      "section",
      { class: `stack ${level}` },
      el("h2", {}, GROUPS[level]),
      level === "idea"
        ? el("div", { class: "card folded" }, found.map((item) => more(item.title, stack(about(item)))))
        : found.map((item) => card(el("h3", {}, item.title), about(item))),
    );
  };
  return {
    step: example ? "example" : `report:${report.id}`,
    parts: [
      example &&
        el(
          "section",
          { class: "card example" },
          p(el("strong", {}, "This is a made-up shop. "), "The checks are the real ones."),
          !state.report && row(link("connect", "Connect my Google Ads", "button")),
        ),
      stack(
        el("p", { class: "muted" }, `${report.shop}, ${report.period}`),
        el("h1", {}, report.headline),
        el("p", { class: "lead" }, report.story),
      ),
      el(
        "div",
        { class: "grid numbers" },
        numbers.map(({ label, value, note }) =>
          el(
            "div",
            { class: "card number" },
            el("p", {}, label, el("strong", {}, value)),
            note && el("p", { class: "muted small" }, note),
          ),
        ),
      ),
      stack(top),
      group("fix"),
      lookBack(changes, report, example),
      group("look"),
      suggestions(report),
      yourself(report),
      group("idea"),
      stack(
        report.fine.length > 0 && [el("h2", {}, "Checked, and fine"), ticks(report.fine)],
        report.missing.length > 0 && [el("h2", {}, "Not in this report"), ticks(report.missing, "missing")],
      ),
      guide(report.hints),
      !example && row(button("Make a new report", makeReport, "second")),
    ],
  };
}

/* What one more connection would add. Nobody needs all of them, so it is folded and last. */
function guide(hints) {
  if (!hints.length) return null;
  const about = (hint) => [
    hint.state === "broken" && p(el("strong", {}, "Not read this time: "), hint.now),
    p(el("strong", {}, "What it adds: "), hint.adds),
    p(el("strong", {}, "Without it: "), hint.without),
    cases(hint),
    hint.link && p(outside(hint.link, "Open Google's page")),
    p(`${hint.state === "broken" ? "If it stays like this, connect it again" : "To connect it"}. Type this in a terminal window:`),
    terminal(hint.command, `connect ${hint.name}`),
  ];
  const title = ({ name, state: how }) =>
    how === "broken" ? [el("strong", { class: "wait" }, "Look at this: "), name] : name;
  return el(
    "section",
    { class: "stack" },
    el("h2", {}, "What would show you more"),
    p("Everything here works without these. Each one adds something, and you can connect it any time."),
    el("div", { class: "card folded" }, hints.map((hint) => more(title(hint), stack(about(hint))))),
  );
}

/** Where an owner may stand with one connection, and what to do then. */
const cases = ({ cases: list }) =>
  list.length > 0 &&
  el("dl", {}, list.map(({ when, do: todo }) => [el("dt", {}, `${when}?`), el("dd", {}, todo)]));

/* Every change in the ads, and what the days before and after say about it. Small changes
   have no verdict: they are only listed. */
function lookBack(changes, { changes_since: since, wait }, example) {
  if (!changes.length) return null;
  const judged = changes.filter((change) => change.verdict);
  const small = changes.filter((change) => !change.verdict);
  const facts = ({ line, new: isNew }) =>
    el("p", { class: "muted small" }, isNew && el("strong", {}, "New: "), line);
  const why = (reasons) =>
    reasons.length > 2
      ? more("Why it was changed", ticks(reasons, "missing"))
      : reasons.length > 0 && p(el("strong", {}, "Why: "), reasons.join(" "));
  const verdict = (change) => el("strong", { class: change.tone }, `${change.verdict}. `);
  const about = (change) => [
    facts(change),
    why(change.why),
    p(verdict(change), change.result),
    change.do && p(el("strong", {}, "What you can do: "), change.do),
    change.notes.map((text) => el("p", { class: "muted small" }, text)),
    change.what.length > 2 &&
      more("Everything that changed", ticks(change.what.map(capital), "missing")),
    change.table && table(change.table, false, example),
  ];
  const line = (change) =>
    el("li", {}, capital(change.title), facts(change), why(change.why));
  return el(
    "section",
    { class: "stack" },
    el("h2", {}, "What changed, and did it help?"),
    el(
      "p",
      { class: "muted" },
      `Ads Agent remembers every change since ${since} and compares the days before and after each one.`,
    ),
    wait && p(wait),
    judged.slice(0, OPEN_CHANGES).map((change) => card(el("h3", {}, change.title), about(change))),
    (judged.length > OPEN_CHANGES || small.length > 0) &&
      el(
        "div",
        { class: "card folded" },
        judged
          .slice(OPEN_CHANGES)
          .map((change) =>
            more(
              [verdict(change), `${change.when}: ${change.title}`],
              stack(about(change)),
            ),
          ),
        small.length > 0 &&
          more(
            small.length === 1 ? "1 small change" : `${small.length} small changes`,
            el("ul", { class: "plain stack", role: "list" }, small.map(line)),
          ),
      ),
  );
}

function suggestions({ proposals, example }) {
  const { model, models, busy, commands } = state;
  const open = proposals.some(({ done, stopped }) => !done && !stopped);
  const asked = proposals.some(({ yours }) => !yours); // the model already wrote some
  let intro;
  let ask;
  if (example) {
    intro = p(`An AI model (${models}, your choice) can write suggestions like these for you. You say yes or no to each one, and every one passes the safety rules first.`);
  } else if (open) {
    intro = [
      p("Nothing here changes by itself. To say yes or no to each one, type this in a terminal window:"),
      terminal(commands.apply, "answer the suggestions"),
    ];
  } else if (proposals.length) intro = p("Nothing here waits for your answer.");
  if (busy?.job === "suggest") ask = card(waiting(`${model} needs a few minutes. You can keep reading.`));
  else if (model && !asked && !example) {
    ask = [
      p(`${model} can look at this report and suggest changes. That takes a few minutes and runs on your own ${model} account.`),
      row(button("Ask for suggestions", suggest, "second")),
    ];
  } else if (!asked && !example) {
    ask = [
      p(`With an AI model (${models}) Ads Agent can also suggest changes, one yes or no at a time. To connect one, type this in a terminal window:`),
      terminal(commands.model, "connect an AI model"),
    ];
  }
  const list = proposals.map(({ title, why, effect, careful, undo, stopped, done }) =>
    card(
      el("h3", {}, title),
      stopped && el("p", { class: "stopped" }, el("strong", {}, "Stopped by a safety rule: "), `${stopped}.`),
      done && el("p", { class: "good" }, el("strong", {}, "Done. "), "It is in your ads now."),
      why && p(why),
      !stopped && !done && effect && p(el("strong", {}, "What happens: "), effect),
      !stopped && !done && careful && el("p", { class: "wait" }, el("strong", {}, "Careful: "), careful),
      !stopped && p(el("strong", {}, "To undo it: "), undo),
    ),
  );
  const heading = el("h2", { id: "suggestions", tabindex: -1 }, "Suggestions");
  return el("section", { class: "stack" }, heading, intro, list, ask);
}

/* What only the owner decides: money, and what the ads say. */
function yourself({ until, example }) {
  return el(
    "section",
    { class: "stack" },
    el("h2", {}, "Change something yourself"),
    p("You decide what one click may cost, how much you spend a day and what your ads say, for good or only until a day. Ads Agent asks step by step and tells you what happens before anything changes."),
    !example && [p("Type this in a terminal window:"), terminal(state.commands.edit, "change something")],
    until.map((text) => p(text)),
  );
}

async function suggest() {
  await api("suggest", {});
  await refresh();
  document.querySelector("#suggestions").focus({ preventScroll: true }); // the button is gone
}

/* Without a name for the first column, that column names the rows. */
function table({ label, columns, rows, more: rest }, open, example) {
  const named = columns[0] === "";
  const amounts = columns.map((_, i) => rows.every((cells) => AMOUNT.test(cells[i])) && "amount");
  const cell = (text) =>
    !example && text.startsWith("https://") ? outside(text, text) : text;
  const body = el(
    "table",
    {},
    el("caption", { class: "visually-hidden" }, label),
    el(
      "thead",
      {},
      el(
        "tr",
        {},
        columns.map((name, i) => (name ? el("th", { scope: "col", class: amounts[i] }, name) : el("td"))),
      ),
    ),
    el(
      "tbody",
      {},
      rows.map((cells) =>
        el(
          "tr",
          {},
          cells.map((text, i) =>
            named && i === 0
              ? el("th", { scope: "row" }, text)
              : el("td", { class: amounts[i] }, cell(text)),
          ),
        ),
      ),
    ),
  );
  const list = more(label, el("div", { class: "scroll" }, body), rest > 0 && p(`and ${rest} more`));
  list.open = open;
  return list;
}

const capital = (text) => text.charAt(0).toUpperCase() + text.slice(1);

// ----------------------------------------------------------------- start

addEventListener("hashchange", () => {
  if (location.hash === "#content" || !state) return;
  wantsKey = false;
  draw().catch(fail);
});

// Coming back with the browser's Back button can bring up an old copy of the page.
addEventListener("pageshow", (event) => event.persisted && refresh().catch(fail));

quit.addEventListener("click", () =>
  attempt(quit, async () => {
    await api("quit", {});
    finish("Ads Agent has stopped", "Nothing keeps running. You can close this page and the start window.");
  }),
);

const key = /^#key=(.+)$/.exec(location.hash);
if (key) {
  sessionStorage.setItem(KEY, key[1]);
  history.replaceState(null, "", sessionStorage.getItem(BACK) ?? "/");
  sessionStorage.removeItem(BACK);
}
refresh().catch(fail);
