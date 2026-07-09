/* AskKartik.AI — frontend logic
 * - Accounts: login / register, session cookie handled by the server
 * - Conversations & messages are stored server-side (per user) via the API
 * - Streaming replies via Server-Sent Events from /api/chat
 */

const THEME_KEY = 'askkartik.theme';

const els = {
  authScreen: document.getElementById('authScreen'),
  authForm: document.getElementById('authForm'),
  authEmail: document.getElementById('authEmail'),
  authPassword: document.getElementById('authPassword'),
  authError: document.getElementById('authError'),
  authSubmit: document.getElementById('authSubmit'),
  authToggle: document.getElementById('authToggle'),
  authTogglePrompt: document.getElementById('authTogglePrompt'),
  authSub: document.getElementById('authSub'),
  authDivider: document.getElementById('authDivider'),
  googleBtn: document.getElementById('googleBtn'),

  app: document.getElementById('app'),
  messages: document.getElementById('messages'),
  input: document.getElementById('input'),
  sendBtn: document.getElementById('sendBtn'),
  newChatBtn: document.getElementById('newChatBtn'),
  convList: document.getElementById('conversationList'),
  sidebar: document.getElementById('sidebar'),
  overlay: document.getElementById('overlay'),
  menuBtn: document.getElementById('menuBtn'),
  themeBtn: document.getElementById('themeBtn'),
  userName: document.getElementById('userName'),
  logoutBtn: document.getElementById('logoutBtn'),
};

const SUGGESTIONS = [
  { title: 'Explain a concept', text: 'Explain how neural networks work in simple terms.' },
  { title: 'Write some code', text: 'Write a Python function to check if a number is prime.' },
  { title: 'Brainstorm ideas', text: 'Give me 5 creative project ideas for a portfolio.' },
  { title: 'Help me write', text: 'Draft a short, professional out-of-office email.' },
];

let currentUser = null;   // { email, name }
let conversations = [];   // [{ id, title }]
let activeId = null;      // null = new, not-yet-created chat

/* Display name: the Google name, else the part before "@" in the email. */
function userDisplayName() {
  if (currentUser && currentUser.name && currentUser.name.trim()) return currentUser.name.trim();
  if (currentUser && currentUser.email) return currentUser.email.split('@')[0];
  return 'You';
}

/* Initials: two letters if the name has two+ words, otherwise one. */
function userInitials() {
  const parts = userDisplayName().trim().split(/\s+/).filter(Boolean);
  if (parts.length >= 2) return (parts[0][0] + parts[1][0]).toUpperCase();
  return (parts[0] ? parts[0][0] : '?').toUpperCase();
}
let abortController = null;
let isStreaming = false;
let authMode = 'login';

/* ---------- API helpers ---------- */
async function api(path, options = {}) {
  const res = await fetch(path, {
    headers: { 'Content-Type': 'application/json' },
    ...options,
  });
  return res;
}

/* ---------- Auth ---------- */
function setAuthMode(mode) {
  authMode = mode;
  els.authError.textContent = '';
  if (mode === 'login') {
    els.authSub.textContent = 'Sign in to continue to your assistant';
    els.authSubmit.textContent = 'Sign in';
    els.authTogglePrompt.textContent = "Don't have an account?";
    els.authToggle.textContent = 'Create one';
    els.authPassword.autocomplete = 'current-password';
  } else {
    els.authSub.textContent = 'Create an account to save your chats';
    els.authSubmit.textContent = 'Sign up';
    els.authTogglePrompt.textContent = 'Already have an account?';
    els.authToggle.textContent = 'Sign in';
    els.authPassword.autocomplete = 'new-password';
  }
}

async function handleAuthSubmit(e) {
  e.preventDefault();
  const email = els.authEmail.value.trim();
  const password = els.authPassword.value;
  els.authError.textContent = '';
  els.authSubmit.disabled = true;

  try {
    const endpoint = authMode === 'login' ? '/api/auth/login' : '/api/auth/register';
    const res = await api(endpoint, { method: 'POST', body: JSON.stringify({ email, password }) });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || 'Something went wrong.');
    await enterApp(data);
  } catch (err) {
    els.authError.textContent = err.message;
  } finally {
    els.authSubmit.disabled = false;
  }
}

async function handleGoogleCredential(response) {
  els.authError.textContent = '';
  try {
    const res = await api('/api/auth/google', {
      method: 'POST',
      body: JSON.stringify({ credential: response.credential }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || 'Google sign-in failed.');
    await enterApp(data);
  } catch (err) {
    els.authError.textContent = err.message;
  }
}

async function logout() {
  await api('/api/auth/logout', { method: 'POST' });
  currentUser = null;
  conversations = [];
  activeId = null;
  els.app.hidden = true;
  els.authScreen.hidden = false;
  els.authEmail.value = '';
  els.authPassword.value = '';
  setAuthMode('login');
}

async function enterApp(user) {
  currentUser = user;
  els.userName.textContent = (user && (user.name || user.email)) || 'Account';
  els.authScreen.hidden = true;
  els.app.hidden = false;
  await loadConversations();
  if (conversations.length > 0) {
    await selectConversation(conversations[0].id);
  } else {
    startNewChat();
  }
}

/* Load the Google Sign-In button if a Client ID is configured on the server. */
async function initGoogleSignIn() {
  let clientId = '';
  try {
    const res = await api('/api/config');
    clientId = (await res.json()).googleClientId || '';
  } catch { /* ignore */ }
  if (!clientId) return; // no Client ID → button stays hidden

  // Wait for the Google Identity Services script to load, then render.
  let tries = 0;
  const timer = setInterval(() => {
    if (window.google && google.accounts && google.accounts.id) {
      clearInterval(timer);
      google.accounts.id.initialize({ client_id: clientId, callback: handleGoogleCredential });
      google.accounts.id.renderButton(els.googleBtn, {
        theme: 'outline', size: 'large', width: 320, text: 'continue_with',
      });
      els.authDivider.hidden = false;
    } else if (++tries > 40) {
      clearInterval(timer); // give up after ~4s
    }
  }, 100);
}

/* ---------- Conversations ---------- */
async function loadConversations() {
  const res = await api('/api/conversations');
  conversations = res.ok ? await res.json() : [];
  renderSidebar();
}

function startNewChat() {
  activeId = null;
  renderSidebar();
  renderMessages([]);
  els.input.focus();
  closeSidebarMobile();
}

async function selectConversation(id) {
  const res = await api(`/api/conversations/${id}`);
  if (!res.ok) return;
  const conv = await res.json();
  activeId = conv.id;
  renderSidebar();
  renderMessages(conv.messages);
  closeSidebarMobile();
}

async function deleteConversation(id, ev) {
  ev.stopPropagation();
  await api(`/api/conversations/${id}`, { method: 'DELETE' });
  conversations = conversations.filter((c) => c.id !== id);
  if (activeId === id) {
    if (conversations.length > 0) await selectConversation(conversations[0].id);
    else startNewChat();
  } else {
    renderSidebar();
  }
}

/* ---------- Rendering: sidebar ---------- */
function renderSidebar() {
  els.convList.innerHTML = '';
  conversations.forEach((conv) => {
    const item = document.createElement('div');
    item.className = 'conv-item' + (conv.id === activeId ? ' active' : '');
    item.onclick = () => selectConversation(conv.id);

    const title = document.createElement('span');
    title.className = 'conv-title';
    title.textContent = conv.title || 'New chat';

    const del = document.createElement('button');
    del.className = 'del-btn';
    del.innerHTML = '🗑';
    del.title = 'Delete chat';
    del.onclick = (e) => deleteConversation(conv.id, e);

    item.append('💬 ', title, del);
    els.convList.appendChild(item);
  });
}

/* ---------- Rendering: messages ---------- */
function renderMessages(messages) {
  els.messages.innerHTML = '';
  if (!messages || messages.length === 0) {
    renderWelcome();
    return;
  }
  const inner = document.createElement('div');
  inner.className = 'messages-inner';
  messages.forEach((m) => inner.appendChild(buildMessageEl(m.role, m.content)));
  els.messages.appendChild(inner);
  scrollToBottom();
}

function renderWelcome() {
  const wrap = document.createElement('div');
  wrap.className = 'welcome';
  wrap.innerHTML = `
    <img class="big-avatar" src="icon.jpeg" alt="AskKartik" />
    <h2>Hi, I'm AskKartik.AI 👋</h2>
    <p>Your personal AI assistant. Ask me anything, or try one of these:</p>
    <div class="suggestions"></div>
  `;
  const grid = wrap.querySelector('.suggestions');
  SUGGESTIONS.forEach((s) => {
    const btn = document.createElement('button');
    btn.className = 'suggestion';
    btn.innerHTML = `<strong>${s.title}</strong><span>${s.text}</span>`;
    btn.onclick = () => { els.input.value = s.text; autoGrow(); sendMessage(); };
    grid.appendChild(btn);
  });
  els.messages.appendChild(wrap);
}

function buildMessageEl(role, content) {
  const msg = document.createElement('div');
  msg.className = `msg ${role}`;

  const avatar = document.createElement('div');
  avatar.className = 'msg-avatar';
  if (role === 'assistant') avatar.innerHTML = '<img src="icon.jpeg" alt="AI" />';
  else avatar.textContent = userInitials();

  const body = document.createElement('div');
  body.className = 'msg-body';
  const roleLabel = document.createElement('div');
  roleLabel.className = 'msg-role';
  roleLabel.textContent = role === 'assistant' ? 'AskKartik.AI' : userDisplayName();
  const contentEl = document.createElement('div');
  contentEl.className = 'msg-content';
  if (role === 'assistant') renderMarkdown(contentEl, content);
  else contentEl.textContent = content;

  body.append(roleLabel, contentEl);
  msg.append(avatar, body);
  return msg;
}

/* ---------- Markdown ---------- */
function renderMarkdown(el, text) {
  if (window.marked && window.DOMPurify) {
    el.innerHTML = DOMPurify.sanitize(marked.parse(text || ''));
    enhanceCodeBlocks(el);
  } else {
    el.textContent = text || '';
  }
}

function enhanceCodeBlocks(el) {
  el.querySelectorAll('pre').forEach((pre) => {
    if (pre.parentElement.classList.contains('code-block')) return;
    const wrap = document.createElement('div');
    wrap.className = 'code-block';
    pre.parentNode.insertBefore(wrap, pre);
    wrap.appendChild(pre);
    const btn = document.createElement('button');
    btn.className = 'copy-code';
    btn.textContent = 'Copy';
    btn.onclick = () => {
      navigator.clipboard.writeText(pre.innerText);
      btn.textContent = 'Copied!';
      setTimeout(() => (btn.textContent = 'Copy'), 1500);
    };
    wrap.appendChild(btn);
  });
}

/* ---------- Sending & streaming ---------- */
async function sendMessage() {
  const text = els.input.value.trim();
  if (!text || isStreaming) return;

  // Create the conversation on the server if this is a fresh chat
  const isNew = activeId === null;
  if (isNew) {
    const res = await api('/api/conversations', { method: 'POST' });
    if (!res.ok) return;
    const conv = await res.json();
    activeId = conv.id;
    conversations.unshift({ id: conv.id, title: 'New chat' });
    renderSidebar();
  }

  els.input.value = '';
  autoGrow();

  // Ensure the messages container exists (welcome screen may be showing)
  let inner = els.messages.querySelector('.messages-inner');
  if (!inner) {
    els.messages.innerHTML = '';
    inner = document.createElement('div');
    inner.className = 'messages-inner';
    els.messages.appendChild(inner);
  }
  inner.appendChild(buildMessageEl('user', text));

  const aiEl = buildMessageEl('assistant', '');
  const aiContent = aiEl.querySelector('.msg-content');
  aiContent.innerHTML = '<div class="typing"><span></span><span></span><span></span></div>';
  inner.appendChild(aiEl);
  scrollToBottom();

  setStreaming(true);
  abortController = new AbortController();

  let reply = '';
  try {
    const res = await fetch('/api/chat', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ conversation_id: activeId, message: text }),
      signal: abortController.signal,
    });

    if (!res.ok || !res.body) {
      const data = await res.json().catch(() => ({}));
      throw new Error(data.error || 'Request failed');
    }

    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buffer = '';
    let started = false;

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split('\n');
      buffer = lines.pop();

      for (const line of lines) {
        const t = line.trim();
        if (!t.startsWith('data:')) continue;
        const payload = t.slice(5).trim();
        if (payload === '[DONE]') break;
        try {
          const obj = JSON.parse(payload);
          if (obj.error) throw new Error(obj.error);
          if (obj.status) {
            aiContent.innerHTML = `<div class="status-note">${obj.status}</div>`;
            scrollToBottom();
            continue;
          }
          if (obj.token) {
            if (!started) { aiContent.innerHTML = ''; started = true; }
            reply += obj.token;
            renderMarkdown(aiContent, reply);
            aiContent.insertAdjacentHTML('beforeend', '<span class="caret"></span>');
            scrollToBottom();
          }
        } catch (err) {
          if (err instanceof SyntaxError) continue;
          throw err;
        }
      }
    }
    renderMarkdown(aiContent, reply || '_(no response)_');
  } catch (err) {
    if (err.name === 'AbortError') {
      renderMarkdown(aiContent, reply + (reply ? '\n\n' : '') + '_⏹ Stopped._');
    } else {
      console.error(err);
      aiContent.innerHTML = '';
      aiContent.textContent = '⚠️ ' + (err.message || 'Something went wrong. Please try again.');
    }
  } finally {
    setStreaming(false);
    abortController = null;
    scrollToBottom();
    if (isNew) await loadConversations(); // refresh to pick up the server-generated title
  }
}

function stopStreaming() {
  if (abortController) abortController.abort();
}

function setStreaming(on) {
  isStreaming = on;
  els.sendBtn.classList.toggle('stop', on);
  els.sendBtn.textContent = on ? '■' : '➤';
  els.sendBtn.title = on ? 'Stop' : 'Send';
}

/* ---------- UI helpers ---------- */
function scrollToBottom() { els.messages.scrollTop = els.messages.scrollHeight; }
function autoGrow() {
  els.input.style.height = 'auto';
  els.input.style.height = Math.min(els.input.scrollHeight, 180) + 'px';
}
function openSidebarMobile() { els.sidebar.classList.add('open'); els.overlay.classList.add('show'); }
function closeSidebarMobile() { els.sidebar.classList.remove('open'); els.overlay.classList.remove('show'); }

/* ---------- Theme ---------- */
function applyTheme(theme) {
  document.documentElement.setAttribute('data-theme', theme);
  els.themeBtn.textContent = theme === 'dark' ? '☀️' : '🌙';
  localStorage.setItem(THEME_KEY, theme);
}
function toggleTheme() {
  const current = document.documentElement.getAttribute('data-theme') === 'dark' ? 'dark' : 'light';
  applyTheme(current === 'dark' ? 'light' : 'dark');
}

/* ---------- Events ---------- */
els.authForm.onsubmit = handleAuthSubmit;
els.authToggle.onclick = (e) => { e.preventDefault(); setAuthMode(authMode === 'login' ? 'register' : 'login'); };
els.logoutBtn.onclick = logout;
els.sendBtn.onclick = () => (isStreaming ? stopStreaming() : sendMessage());
els.newChatBtn.onclick = startNewChat;
els.menuBtn.onclick = openSidebarMobile;
els.overlay.onclick = closeSidebarMobile;
els.themeBtn.onclick = toggleTheme;
els.input.addEventListener('input', autoGrow);
els.input.addEventListener('keydown', (e) => {
  if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); sendMessage(); }
});

/* ---------- Init ---------- */
(async function init() {
  applyTheme(localStorage.getItem(THEME_KEY) || 'light');
  setAuthMode('login');
  initGoogleSignIn(); // render the Google button so it's ready on the auth screen
  const res = await api('/api/me');
  if (res.ok) {
    await enterApp(await res.json());
  } else {
    els.authScreen.hidden = false;
  }
})();
