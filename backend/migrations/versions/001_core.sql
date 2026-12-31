CREATE TABLE account (
	id UUID NOT NULL,
	username VARCHAR NOT NULL,
	password_hash VARCHAR NOT NULL,
	PRIMARY KEY (id),
	UNIQUE (username)
);

CREATE TABLE book (
	id UUID NOT NULL,
	owner_id UUID NOT NULL,
	title VARCHAR NOT NULL,
	revision INTEGER NOT NULL,
	catalog_version INTEGER NOT NULL,
	profile_version INTEGER NOT NULL,
	memory_version INTEGER NOT NULL,
	profile JSONB NOT NULL,
	revoked BOOLEAN NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	UNIQUE (owner_id, id),
	FOREIGN KEY(owner_id) REFERENCES account (id)
);

CREATE TABLE login (
	digest VARCHAR NOT NULL,
	owner_id UUID NOT NULL,
	expires_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (digest),
	FOREIGN KEY(owner_id) REFERENCES account (id)
);

CREATE INDEX ix_login_owner_id ON login (owner_id);

CREATE TABLE job (
	owner_id UUID NOT NULL,
	book_id UUID NOT NULL,
	id UUID NOT NULL,
	revision INTEGER NOT NULL,
	memory_version INTEGER NOT NULL,
	kind VARCHAR NOT NULL,
	key VARCHAR NOT NULL,
	queue VARCHAR NOT NULL,
	payload JSONB NOT NULL,
	attempt INTEGER NOT NULL,
	status VARCHAR NOT NULL,
	queue_id BIGINT,
	external BOOLEAN NOT NULL,
	error VARCHAR,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	available_at TIMESTAMP WITH TIME ZONE NOT NULL,
	heartbeat TIMESTAMP WITH TIME ZONE,
	PRIMARY KEY (id),
	FOREIGN KEY(owner_id, book_id) REFERENCES book (owner_id, id),
	UNIQUE (owner_id, book_id, kind, key)
);

CREATE INDEX job_dispatch ON job (status, available_at);

CREATE INDEX job_history ON job (owner_id, book_id, created_at);

CREATE TABLE material (
	owner_id UUID NOT NULL,
	book_id UUID NOT NULL,
	version INTEGER NOT NULL,
	profile JSONB NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (book_id, version),
	FOREIGN KEY(owner_id, book_id) REFERENCES book (owner_id, id)
);

CREATE TABLE receipt (
	owner_id UUID NOT NULL,
	book_id UUID NOT NULL,
	operation_id UUID NOT NULL,
	fingerprint VARCHAR NOT NULL,
	response JSONB NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (book_id, operation_id),
	FOREIGN KEY(owner_id, book_id) REFERENCES book (owner_id, id)
);

CREATE TABLE upload (
	owner_id UUID NOT NULL,
	book_id UUID NOT NULL,
	id UUID NOT NULL,
	filename VARCHAR NOT NULL,
	size INTEGER NOT NULL,
	sha256 VARCHAR NOT NULL,
	encoding VARCHAR NOT NULL,
	status VARCHAR NOT NULL,
	chunk_size INTEGER NOT NULL,
	received JSONB NOT NULL,
	warnings JSONB NOT NULL,
	chapter_count INTEGER NOT NULL,
	parser_version INTEGER NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(owner_id, book_id) REFERENCES book (owner_id, id),
	UNIQUE (owner_id, book_id, id)
);

CREATE TABLE volume (
	owner_id UUID NOT NULL,
	book_id UUID NOT NULL,
	id UUID NOT NULL,
	title VARCHAR NOT NULL,
	position INTEGER NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(owner_id, book_id) REFERENCES book (owner_id, id),
	UNIQUE (owner_id, book_id, id)
);

CREATE TABLE head (
	owner_id UUID NOT NULL,
	book_id UUID NOT NULL,
	id UUID NOT NULL,
	volume_id UUID,
	position INTEGER NOT NULL,
	title VARCHAR NOT NULL,
	version INTEGER NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(owner_id, book_id) REFERENCES book (owner_id, id),
	UNIQUE (owner_id, book_id, id),
	FOREIGN KEY(owner_id, book_id, volume_id) REFERENCES volume (owner_id, book_id, id)
);

CREATE INDEX head_order ON head (owner_id, book_id, position);

CREATE TABLE staged (
	owner_id UUID NOT NULL,
	book_id UUID NOT NULL,
	upload_id UUID NOT NULL,
	position INTEGER NOT NULL,
	parser_version INTEGER NOT NULL,
	start_byte INTEGER NOT NULL,
	end_byte INTEGER NOT NULL,
	digest VARCHAR NOT NULL,
	parts JSONB NOT NULL,
	chapter_id UUID,
	volume_id UUID,
	title VARCHAR NOT NULL,
	paragraphs JSONB NOT NULL,
	PRIMARY KEY (upload_id, position),
	FOREIGN KEY(owner_id, book_id) REFERENCES book (owner_id, id),
	FOREIGN KEY(owner_id, book_id, upload_id) REFERENCES upload (owner_id, book_id, id)
);

CREATE TABLE edition (
	owner_id UUID NOT NULL,
	book_id UUID NOT NULL,
	chapter_id UUID NOT NULL,
	version INTEGER NOT NULL,
	revision INTEGER NOT NULL,
	title VARCHAR NOT NULL,
	paragraphs JSONB NOT NULL,
	lineage JSONB NOT NULL,
	restored_from INTEGER,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (chapter_id, version),
	FOREIGN KEY(owner_id, book_id) REFERENCES book (owner_id, id),
	FOREIGN KEY(owner_id, book_id, chapter_id) REFERENCES head (owner_id, book_id, id)
);
