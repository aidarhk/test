

create table if not exists teatchers (
	id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
	user_id BIGINT NOT NULL UNIQUE
		REFERENCES users(id) ON DELETE CASCADE,
)

create table if not exists students (
	id PRIMARY KEY,
	teacher_id BIGINT NOT NULL
		REFERENCES teachers(id) ON DELETE CASCADE,
	user_id BIGINT NOT NULL UNIQUE
		REFERENCES users(id) ON DELETE CASCADE,
	name,
	bio,
	phone

)