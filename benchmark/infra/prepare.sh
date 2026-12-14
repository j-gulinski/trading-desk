# The samples use the Books schema and runtime APIs from the published experiment.
revision=11865e6e91dc5e1b820ecc4a9a83d56a0d8ad2bb
git cat-file -e "$revision^{commit}" || {
  echo "Benchmark needs Git history through $revision. Use a full clone." >&2
  exit 1
}

if [[ $RESULTS == /* || /$RESULTS/ == */../* ]]; then
  echo "RESULTS must stay inside the run directory" >&2
  exit 1
fi

mkdir -p runs
work=$(mktemp -d runs/experiment-XXXXXXXX)
git -C .. archive "$revision" -- alembic.ini db libs services/books-service | tar -x -C "$work"
mkdir "$work/benchmark"
cp -R core_sample downstream_stub infra sample_asgi sample_wsgi tools *.py "$work/benchmark/"
cd "$work/benchmark"
echo "New measurements in $PWD/$RESULTS"

export COMPOSE_FILE=infra/compose.yml COMPOSE_PROJECT_NAME="trading-desk-benchmark-$$"
trap 'docker compose down -v' EXIT
docker compose build loadgen
