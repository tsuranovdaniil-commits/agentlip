-- Global Memory PostgreSQL Schema for AgentLip
CREATE SCHEMA IF NOT EXISTS knowledge;

-- Таблица мастер-документов
CREATE TABLE IF NOT EXISTS knowledge.documents (
    doc_uid         UUID PRIMARY KEY DEFAULT gen_random_bytes(),
    owner_ministry  TEXT NOT NULL,
    classification  TEXT NOT NULL DEFAULT 'public', -- 'public' или 'secret'
    allowed_ministries TEXT[] DEFAULT ARRAY[]::TEXT[], -- ACL ведомств с доступом
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Таблица версий документов
CREATE TABLE IF NOT EXISTS knowledge.document_versions (
    version_uid     UUID PRIMARY KEY DEFAULT gen_random_bytes(),
    doc_uid         UUID NOT NULL REFERENCES knowledge.documents(doc_uid) ON DELETE CASCADE,
    version_number  INT NOT NULL DEFAULT 1,
    content_hash    TEXT NOT NULL,
    content_text    TEXT NOT NULL,
    is_latest       BOOLEAN NOT NULL DEFAULT TRUE,
    needs_vector_sync BOOLEAN NOT NULL DEFAULT TRUE,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Индекс для получения только последней версии каждого документа
CREATE UNIQUE INDEX IF NOT EXISTS idx_latest_doc_version 
ON knowledge.document_versions (doc_uid) WHERE is_latest = TRUE;

-- Выделенные агрегированные карточки сущностей и связей (создает RLM систематизатор)
CREATE TABLE IF NOT EXISTS knowledge.aggregated_cards (
    card_uid        UUID PRIMARY KEY DEFAULT gen_random_bytes(),
    entity_name     TEXT NOT NULL,
    entity_type     TEXT NOT NULL,
    summary_text    TEXT NOT NULL,
    source_doc_uids UUID[] DEFAULT ARRAY[]::UUID[],
    owner_ministry  TEXT NOT NULL,
    classification  TEXT NOT NULL DEFAULT 'public',
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Функция проверки прав доступа (ACL)
CREATE OR REPLACE FUNCTION knowledge.can_access(
    p_classification TEXT,
    p_owner TEXT,
    p_allowed TEXT[],
    p_requester TEXT
) RETURNS BOOLEAN AS $$
BEGIN
    -- Публичные знания доступны всем
    IF p_classification = 'public' THEN
        RETURN TRUE;
    END IF;

    -- Секретный контур доступен владельцу или ведомствам из списка доступа
    IF p_owner = p_requester OR p_requester = ANY(p_allowed) THEN
        RETURN TRUE;
    END IF;

    RETURN FALSE;
END;
$$ LANGUAGE plpgsql IMMUTABLE;
