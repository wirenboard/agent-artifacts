.PHONY: test ci-test

test:
	uv run --locked pytest -q

# Образ берётся по ID, а не по тегу, чтобы параллельные сборки на общем docker не подменили его друг другу.
ci-test:
	id=$$(docker build -q -f Dockerfile.ci .) && docker run --rm "$$id" make test
