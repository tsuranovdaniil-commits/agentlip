// AgentLip Russian Web UI Application (Claude Desktop Style)

// Dynamic state management
let appState = JSON.parse(localStorage.getItem('agentlip_state')) || {
    projects: [
        {
            id: 'p-ungrouped',
            name: 'Ungrouped',
            chats: []
        }
    ]
};

// Состояние из localStorage может быть повреждено/устаревшим
if (!Array.isArray(appState.projects)) appState.projects = [];
appState.projects.forEach(p => { if (!Array.isArray(p.chats)) p.chats = []; });

function escapeHtml(str) {
    return String(str == null ? '' : str).replace(/[&<>"']/g, ch => ({
        '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
    }[ch]));
}

// Гарантирует, что есть хотя бы один проект, куда можно положить чат
function ensureDefaultProject() {
    if (appState.projects.length === 0) {
        appState.projects.push({
            id: 'p-' + Date.now(),
            name: 'Основной проект',
            chats: []
        });
    }
    return appState.projects[0];
}

const FILE_TREE_DATA = [
    { type: 'dir', name: '_reference' },
    { type: 'dir', name: 'backend' },
    { type: 'dir', name: 'web' },
    { type: 'file', name: '00-AI-PROMPT.md', path: '00-AI-PROMPT.md', content: '# ИИ Инструкция\nСистема AgentLip Липецкой области' },
    { type: 'file', name: 'README.md', path: 'README.md', content: '# AgentLip Agent\nИИ-Агент Липецкой области' }
];

const TOOLS_CONFIG = [
    { id: 'transcription', name: '🎙️ Транскрибация аудио' },
    { id: 'doc-pdf', name: '📄 Создание DOCX & PDF' },
    { id: 'meeting-minutes', name: '📝 Протокол встреч' },
    { id: 'ocr', name: '👁️ OCR Сканер' },
    { id: 'connect_source', name: '🔌 1С и SQL' }
];

let activeTools = new Set();
let activeChatId = null;
let selectedFilePath = "";
let contextMenuTarget = null; // { projectId, chatId }

document.addEventListener('DOMContentLoaded', () => {
    // Если пусто, создадим первый чат
    const startProject = ensureDefaultProject();
    if (startProject.chats.length === 0) {
        createNewChat();
    } else {
        selectChat(startProject.chats[0].id);
    }
    
    renderGroupedHistory();
    renderFileTree();
    checkHealth();
    setInterval(checkHealth, 10000);

    // Закрытие контекстного меню при клике вне
    document.addEventListener('click', (e) => {
        const menu = document.getElementById('chat-context-menu');
        if (menu.style.display === 'block' && !e.target.closest('.chat-options-btn') && !e.target.closest('.chat-context-menu')) {
            closeContextMenu();
        }
    });

    document.getElementById('menu-rename').addEventListener('click', () => {
        if (contextMenuTarget) initiateRename(contextMenuTarget.projectId, contextMenuTarget.chatId);
        closeContextMenu();
    });

    document.getElementById('menu-delete').addEventListener('click', () => {
        if (contextMenuTarget) deleteChat(contextMenuTarget.projectId, contextMenuTarget.chatId);
        closeContextMenu();
    });
});

function saveState() {
    localStorage.setItem('agentlip_state', JSON.stringify(appState));
    renderGroupedHistory();
}

function renderGroupedHistory() {
    const container = document.getElementById('chat-groups-list');
    container.innerHTML = '';

    appState.projects.forEach(group => {
        const groupEl = document.createElement('div');
        groupEl.className = 'group-container';
        
        const chats = group.chats || [];
        let chatsHtml = '';
        if (chats.length === 0) {
            chatsHtml = `<div class="chat-item" style="color: #64748b; font-style: italic; font-size: 0.75rem; padding-left: 14px;">(Нет диалогов)</div>`;
        } else {
            chats.forEach(chat => {
                const isActive = chat.id === activeChatId;
                // В onclick передаем только id — заголовок selectChat берет из состояния
                chatsHtml += `
                    <div class="chat-item ${isActive ? 'active' : ''}" id="chat-item-${chat.id}" onclick="selectChat('${chat.id}')">
                        <span class="chat-bullet">◦</span>
                        <span class="chat-title" id="chat-title-${chat.id}">${escapeHtml(chat.title)}</span>
                        <button class="chat-options-btn" onclick="openContextMenu(event, '${group.id}', '${chat.id}')">⋮</button>
                    </div>
                `;
            });
        }

        groupEl.innerHTML = `
            <div class="group-title">
                <span class="group-name">${escapeHtml(group.name)}</span>
                <button class="group-delete-btn" title="Удалить проект" onclick="deleteProject('${group.id}', event)">✕</button>
            </div>
            ${chatsHtml}
        `;
        container.appendChild(groupEl);
    });
}

function selectChat(chatId, chatTitle = null) {
    let currentChat = null;
    appState.projects.forEach(p => {
        const c = (p.chats || []).find(c => c.id === chatId);
        if (c) currentChat = c;
    });

    // Чат мог быть удален вместе с проектом — не держим «мертвый» activeChatId
    if (!currentChat) {
        activeChatId = null;
        document.getElementById('current-chat-title').innerText = '';
        document.getElementById('chat-messages').innerHTML = '';
        renderGroupedHistory();
        return;
    }

    activeChatId = chatId;
    const title = currentChat.title || chatTitle || 'Новый разговор';
    document.getElementById('current-chat-title').innerText = title;
    renderGroupedHistory();

    const messagesContainer = document.getElementById('chat-messages');
    messagesContainer.innerHTML = ''; // Clear container

    if (currentChat.messages && currentChat.messages.length > 0) {
        currentChat.messages.forEach(m => {
            appendMessage(m.role, m.content, false); // false = do not save again
        });
    } else {
        messagesContainer.innerHTML = `
            <div class="message system-message">
                <div class="msg-avatar">🤖</div>
                <div class="msg-body">
                    <strong>Диалог загружен: "${escapeHtml(title)}"</strong>
                    <p>Вы находитесь в контексте проекта. Все вызовы фиксируются в песочнице.</p>
                </div>
            </div>
        `;
    }
}

function createNewProject() {
    // Inline-создание проекта: поле ввода вверху списка (как в initiateRename)
    const existing = document.getElementById('new-project-input');
    if (existing) {
        existing.focus();
        return;
    }

    const container = document.getElementById('chat-groups-list');
    const draft = document.createElement('div');
    draft.className = 'group-container';
    draft.id = 'new-project-draft';
    draft.innerHTML = `<input type="text" class="chat-rename-input project-name-input" id="new-project-input" placeholder="Название проекта" />`;
    container.prepend(draft);

    const input = document.getElementById('new-project-input');
    input.focus();

    let finished = false;
    const finish = (commit) => {
        if (finished) return;   // защита от двойного срабатывания Enter -> blur
        finished = true;

        const projName = input.value.trim();
        draft.remove();

        if (commit && projName !== '') {
            appState.projects.unshift({
                id: 'p-' + Date.now(),
                name: projName,
                chats: []
            });
            saveState(); // saveState() сам перерисовывает список
        } else {
            renderGroupedHistory();
        }
    };

    input.addEventListener('blur', () => finish(true));
    input.addEventListener('keydown', (e) => {
        if (e.key === 'Enter') {
            e.preventDefault();
            input.blur();       // Enter -> blur -> commit, как в initiateRename
        } else if (e.key === 'Escape') {
            e.preventDefault();
            finish(false);      // отмена без создания
        }
    });
}

function createNewChat() {
    const newId = 'c-' + Date.now();
    const newTitle = `Новый разговор`;

    // Проектов может не быть вообще (пустой localStorage / удалили последний) —
    // тогда создаем дефолтный, иначе чат уйдет в никуда вместе с сообщениями
    const project = ensureDefaultProject();
    project.chats.unshift({ id: newId, title: newTitle, messages: [] });

    saveState();
    selectChat(newId, newTitle);
}

// Контекстное меню
function openContextMenu(e, projectId, chatId) {
    e.stopPropagation();
    contextMenuTarget = { projectId, chatId };
    const menu = document.getElementById('chat-context-menu');
    menu.style.display = 'block';
    
    // Позиционируем рядом с кнопкой
    const rect = e.target.getBoundingClientRect();
    menu.style.top = `${rect.bottom + 5}px`;
    menu.style.left = `${rect.left - 100}px`;
}

function closeContextMenu() {
    document.getElementById('chat-context-menu').style.display = 'none';
    contextMenuTarget = null;
}

// Переименование
function initiateRename(projectId, chatId) {
    const titleContainer = document.getElementById(`chat-title-${chatId}`);
    const currentTitle = titleContainer.innerText;
    
    titleContainer.innerHTML = `<input type="text" class="chat-rename-input" id="rename-input-${chatId}" value="${currentTitle}" />`;
    
    const input = document.getElementById(`rename-input-${chatId}`);
    input.focus();
    input.select();
    
    input.addEventListener('blur', () => commitRename(projectId, chatId, input.value));
    input.addEventListener('keydown', (e) => {
        if (e.key === 'Enter') {
            e.preventDefault();
            input.blur();
        }
    });
}

function commitRename(projectId, chatId, newTitle) {
    if (!newTitle || newTitle.trim() === '') return renderGroupedHistory();
    
    const project = appState.projects.find(p => p.id === projectId);
    if (project) {
        const chat = project.chats.find(c => c.id === chatId);
        if (chat) {
            chat.title = newTitle.trim();
            saveState();
            if (activeChatId === chatId) {
                document.getElementById('current-chat-title').innerText = chat.title;
            }
        }
    }
}

// Авто-переименование
function autoRenameChatIfNew(chatId, firstPrompt) {
    appState.projects.forEach(project => {
        const chat = project.chats.find(c => c.id === chatId);
        if (chat && chat.title === 'Новый разговор') {
            // Берем первые 3-4 слова, многоточие — только если текст длиннее
            const allWords = firstPrompt.trim().split(/\s+/).filter(Boolean);
            const words = allWords.slice(0, 4).join(' ');
            if (words.length > 0) {
                chat.title = allWords.length > 4 ? words + '...' : words;
                saveState();
                if (activeChatId === chatId) {
                    document.getElementById('current-chat-title').innerText = chat.title;
                }
            }
        }
    });
}

function deleteChat(projectId, chatId) {
    const project = appState.projects.find(p => p.id === projectId);
    if (project) {
        project.chats = project.chats.filter(c => c.id !== chatId);
        saveState();
        if (activeChatId === chatId) {
            if (project.chats.length > 0) {
                selectChat(project.chats[0].id, project.chats[0].title);
            } else {
                activeChatId = null;
                document.getElementById('chat-messages').innerHTML = '';
                document.getElementById('current-chat-title').innerText = '';
                renderGroupedHistory();
            }
        }
    }
}

function deleteProject(projectId, e) {
    if (e) e.stopPropagation();

    const idx = appState.projects.findIndex(p => p.id === projectId);
    if (idx === -1) return;

    const project = appState.projects[idx];
    const chats = project.chats || [];
    const question = chats.length > 0
        ? `Удалить проект «${project.name}» вместе с диалогами (${chats.length})?\nДействие необратимо.`
        : `Удалить проект «${project.name}»?`;
    if (!confirm(question)) return;

    const hadActiveChat = chats.some(c => c.id === activeChatId);
    appState.projects.splice(idx, 1);

    if (hadActiveChat) {
        activeChatId = null;
        const nextProject = appState.projects.find(p => (p.chats || []).length > 0);
        if (nextProject) {
            saveState();
            selectChat(nextProject.chats[0].id);
            return;
        }
        document.getElementById('chat-messages').innerHTML = '';
        document.getElementById('current-chat-title').innerText = '';
    }

    saveState(); // saveState() сам перерисовывает список
}

// Tree and Panel
function renderFileTree(filterText = '') {
    const container = document.getElementById('file-tree-container');
    container.innerHTML = '';
    
    const query = filterText.toLowerCase().trim();
    let count = 0;

    FILE_TREE_DATA.forEach(node => {
        if (query && !node.name.toLowerCase().includes(query)) return;
        count++;

        const row = document.createElement('div');
        if (node.type === 'dir') {
            row.className = 'tree-folder';
            row.innerHTML = `<span>📂</span> <span>${node.name}</span>`;
        } else {
            row.className = 'tree-file';
            row.innerHTML = `<span>📄</span> <span>${node.name}</span>`;
            row.onclick = () => openFilePreview(node);
        }
        container.appendChild(row);
    });

    document.getElementById('files-count-badge').innerText = `${count} файлов`;
}

function filterFilesTree(query) {
    renderFileTree(query);
}

function openFilePreview(fileNode) {
    selectedFilePath = fileNode.path;
    const card = document.getElementById('file-preview-card');
    document.getElementById('preview-filename').innerText = fileNode.name;
    document.getElementById('preview-file-body').innerText = fileNode.content || `Файл ${fileNode.name} находится в песочнице проекта.`;
    card.style.display = 'flex';
}

function closeFilePreview() {
    document.getElementById('file-preview-card').style.display = 'none';
}

function insertFilePathToChat() {
    if (!selectedFilePath) return;
    const input = document.getElementById('user-input');
    input.value += ` [файл: ${selectedFilePath}] `;
    input.focus();
}

function toggleTool(toolId) {
    const btn = document.getElementById(`tool-${toolId}`);
    if (!btn) return;

    if (activeTools.has(toolId)) {
        activeTools.delete(toolId); // Toggle off
        btn.classList.remove('active');
    } else {
        activeTools.add(toolId); // Multi-select
        btn.classList.add('active');
    }

    renderActiveToolsBar();
}

function renderActiveToolsBar() {
    const bar = document.getElementById('selected-skills-bar');
    if (!bar) return;

    if (activeTools.size === 0) {
        bar.innerHTML = `<span class="no-skills-hint">Наведите и кликните на иконки инструментов в верхней шапке справа для выбора</span>`;
        return;
    }

    let html = `<div class="active-skills-list"><strong>Выбранные инструменты (${activeTools.size}):</strong> `;
    activeTools.forEach(toolId => {
        const tool = TOOLS_CONFIG.find(t => t.id === toolId);
        if (tool) {
            html += `<span class="skill-tag" onclick="toggleTool('${tool.id}')">${tool.name} ✕</span> `;
        }
    });
    html += `</div>`;
    bar.innerHTML = html;
}

function toggleFilesPanel() {
    const panel = document.getElementById('files-sidebar');
    const overlay = document.getElementById('sidebar-overlay');
    
    if (window.innerWidth <= 1024) {
        // На мобильных/планшетах используем CSS-классы
        if (panel.classList.contains('open')) {
            panel.classList.remove('open');
            overlay.classList.remove('open');
        } else {
            panel.classList.add('open');
            overlay.classList.add('open');
            // Закрываем левую панель, если открыта
            document.querySelector('.sidebar').classList.remove('open');
        }
    } else {
        // На десктопе используем display: flex/none для сдвига
        if (panel.style.display === 'none' || panel.style.display === '') {
            panel.style.display = 'flex';
        } else {
            panel.style.display = 'none';
        }
    }
}

function toggleSidebar() {
    const sidebar = document.querySelector('.sidebar');
    const overlay = document.getElementById('sidebar-overlay');
    
    if (sidebar.classList.contains('open')) {
        sidebar.classList.remove('open');
        overlay.classList.remove('open');
    } else {
        sidebar.classList.add('open');
        overlay.classList.add('open');
        // Закрываем правую панель
        document.getElementById('files-sidebar').classList.remove('open');
    }
}

function closeSidebars() {
    document.querySelector('.sidebar').classList.remove('open');
    document.getElementById('files-sidebar').classList.remove('open');
    document.getElementById('sidebar-overlay').classList.remove('open');
}

async function checkHealth() {
    try {
        const resp = await fetch('/health');
        if (resp.ok) {
            document.getElementById('system-status-text').innerText = 'Система: Подключен';
        }
    } catch (e) {
        document.getElementById('system-status-text').innerText = 'Система: Автономный режим';
    }
}

function toggleBrowserModal() {
    const modal = document.getElementById('browser-modal');
    const iframe = document.getElementById('novnc-iframe');
    
    const isActive = modal.classList.contains('active');
    if (!isActive) {
        iframe.src = 'http://localhost:6081/vnc.html?autoconnect=true&resize=scale';
        modal.classList.add('active');
    } else {
        modal.classList.remove('active');
    }
}

function checkSubmit(e) {
    if (e.key === 'Enter' && !e.shiftKey) {
        e.preventDefault();
        handleSend(e);
    }
}

let isWaitingForResponse = false;
let currentAbortController = null;

async function handleSend(e) {
    if (e) e.preventDefault();
    if (isWaitingForResponse) return;
    
    const input = document.getElementById('user-input');
    const text = input.value.trim();
    if (!text && activeTools.size === 0) return;

    isWaitingForResponse = true;
    input.disabled = true;

    // Авто-переименование при первой отправке
    if (activeChatId) {
        autoRenameChatIfNew(activeChatId, text);
    }

    let toolsText = '';
    if (activeTools.size > 0) {
        const toolNames = Array.from(activeTools)
            .map(id => TOOLS_CONFIG.find(t => t.id === id)?.name)
            .filter(Boolean)
            .join(', ');
        toolsText = `[Задействованы инструменты: ${toolNames}]\n`;
    }

    const fullPrompt = toolsText + (text || 'Выполни задачу с выбранными инструментами.');

    appendMessage('user', fullPrompt, true);
    input.value = '';

    const loadingId = appendMessage('bot', '⏳ Агент думает...', false);

    // Get current chat messages for context
    let messagesHistory = [];
    if (activeChatId) {
        appState.projects.forEach(p => {
            const c = p.chats.find(c => c.id === activeChatId);
            if (c && c.messages) {
                // Преобразуем роли и берем последние 20 сообщений
                messagesHistory = c.messages.map(m => ({
                    role: (m.role === 'user' ? 'user' : 'assistant'), 
                    content: m.content
                }));
            }
        });
    }
    
    // Если история пуста (или чата нет), добавляем хотя бы текущий запрос
    if (messagesHistory.length === 0) {
        messagesHistory.push({role: 'user', content: fullPrompt});
    } else {
        // Ограничиваем историю
        messagesHistory = messagesHistory.slice(-20);
    }

    currentAbortController = new AbortController();
    const timeoutId = setTimeout(() => currentAbortController.abort(), 95000);

    try {
        const resp = await fetch('/agent/chat', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ messages: messagesHistory }),
            signal: currentAbortController.signal
        });
        
        clearTimeout(timeoutId);
        removeMessage(loadingId);

        let data;
        try {
            data = await resp.json();
        } catch(err) {
            appendMessage('bot', `⚠️ Ошибка сервера. Код: ${resp.status}`, true);
            return;
        }

        if (data && data.reply) {
            appendMessage('bot', data.reply, true);
        } else {
            appendMessage('bot', `⚠️ Ошибка сервера. Некорректный ответ.`, true);
        }
    } catch (e) {
        clearTimeout(timeoutId);
        removeMessage(loadingId);
        if (e.name === 'AbortError') {
            appendMessage('bot', `⚠️ Запрос прерван по тайм-ауту (95с).`, true);
        } else {
            appendMessage('bot', `⚠️ Сервер недоступен. Ошибка: ${e.message}`, true);
        }
    } finally {
        isWaitingForResponse = false;
        input.disabled = false;
        input.focus();
        currentAbortController = null;
    }
}

function appendMessage(sender, text, save = false) {
    const container = document.getElementById('chat-messages');
    const msgId = 'msg-' + Date.now() + Math.random();
    const msg = document.createElement('div');
    msg.className = `message ${sender}-message`;
    msg.id = msgId;

    const avatar = sender === 'user' ? '👤' : '🤖';
    
    // Безопасное добавление контента (XSS protection)
    const bodyEl = document.createElement('div');
    bodyEl.className = 'msg-body';
    bodyEl.innerText = text;
    
    // Если это загрузка, оставляем HTML
    if (text === '⏳ Агент думает...') {
        bodyEl.innerHTML = text;
    } else {
        bodyEl.innerHTML = bodyEl.innerHTML.replace(/\n/g, '<br>');
    }

    msg.innerHTML = `<div class="msg-avatar">${avatar}</div>`;
    msg.appendChild(bodyEl);

    container.appendChild(msg);
    container.scrollTop = container.scrollHeight;

    if (save && activeChatId) {
        appState.projects.forEach(p => {
            const chat = p.chats.find(c => c.id === activeChatId);
            if (chat) {
                if (!chat.messages) chat.messages = [];
                chat.messages.push({ role: sender, content: text });
            }
        });
        saveState();
    }

    return msgId;
}

function removeMessage(id) {
    const el = document.getElementById(id);
    if (el) el.remove();
}
