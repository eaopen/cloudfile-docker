#!/bin/bash
#
# Build the CloudFile image.
#
# The Dockerfile uses the repository root for small runtime assets and passes
# the selected distribution as a named BuildKit context. This avoids copying
# it to a staging directory or scanning unrelated historical distributions.
#
# Run build/cloudfile_14.0/cloudfile-build.sh <version> before this.
#
# The base image must already exist in the Docker image store. This command
# never pulls it and gives build steps no network access.
#
# Usage: ./docker-build.sh <version>            e.g. 14.0.0-cf.0

set -euo pipefail

if [[ $# != 1 ]]; then
    echo ''
    echo 'Usage: ./docker-build.sh $version'
    echo ''
    exit 1
fi

version=$1

here=$(cd "$(dirname "$0")" && pwd)
repo_root=$(cd "$here/../.." && pwd)
receipt=${CF_BUILD_RECEIPT:-$repo_root/build/cloudfile_14.0/build-receipt.json}
python3 "$repo_root/build/cloudfile_14.0/build_receipt.py" verify "$receipt" --recipe "$repo_root" >/dev/null
source "$repo_root/tools/build/build-platform.sh"

dist=$repo_root/build/cloudfile_14.0/seafile-server-${version}
if [[ ! -d $dist ]]; then
    echo "built distribution not found: $dist" >&2
    echo "run build/cloudfile_14.0/cloudfile-build.sh ${version} first" >&2
    exit 1
fi

"$repo_root/tools/build/verify-release-artifact.sh" "$dist"
package_digest=$(python3 "$repo_root/build/cloudfile_14.0/stamp-current-package.py" "$dist" "$version" --receipt "$receipt")
server_commit=$(sed -n 's/^seafile-server: //p' "$dist/cloudfile-build-info.txt")
hub_commit=$(sed -n 's/^seahub: //p' "$dist/cloudfile-build-info.txt")
docker_commit=$(sed -n 's/^cloudfile-docker: //p' "$dist/cloudfile-build-info.txt")
ce_version=$(python3 "$repo_root/build/cloudfile_14.0/read-manifest.py" \
    "$repo_root/release.yaml" ce_anchor.version)
ce_version=${ce_version#v}
ce_version=${ce_version%-server}
label_args=(
    --label "org.opencontainers.image.version=${version}"
    --label "com.cloudfile.seafile.version=${ce_version}"
    --label "com.cloudfile.package.sha256=${package_digest}"
    --label "com.cloudfile.source.seafile-server=${server_commit}"
    --label "com.cloudfile.source.seahub=${hub_commit}"
    --label "com.cloudfile.source.cloudfile-docker=${docker_commit}"
)

# 仓库名取自 manifest，标签**必须**用传入的版本号。
#
# 早先直接拿 manifest 的 image 整串当标签，于是构建 14.0.0-cf.0-local 也会打成
# 14.0.0-cf.0——任何特性分支或本地构建都会悄悄覆盖正式发布标签。默认路径上
# 两个版本号恰好相同，所以这个 bug 一直看不出来。
manifest_image=$(python3 "$repo_root/build/cloudfile_14.0/read-manifest.py" \
    "$repo_root/release.yaml" image)
image="${manifest_image%%:*}:${version}"
base_image=${CF_BASE_IMAGE:-$(python3 \
    "$repo_root/build/cloudfile_14.0/read-manifest.py" \
    "$repo_root/release.yaml" build_base_image)}

if ! docker image inspect "$base_image" >/dev/null 2>&1; then
    echo "build base image is not loaded: $base_image" >&2
    echo "build it on a networked machine with image/cloudfile_14.0/base-build.sh," >&2
    echo "then docker save/load it or pull it from the internal registry first." >&2
    exit 2
fi

# The base image is single-arch. Without an explicit --platform, Docker targets
# the host architecture, so an amd64 base on Apple Silicon (or the reverse)
# fails to resolve with a confusing "pull access denied". Mirror
# build-in-docker.sh: default to the host arch, allow CF_PLATFORM to override,
# and fail fast when the loaded base image does not match.
if [[ -z ${CF_PLATFORM:-} ]]; then
    platform=$(cf_host_platform) || exit 2
else
    platform=$(cf_normalize_platform "$CF_PLATFORM") || exit 2
fi

image_arch=$(docker image inspect --format '{{.Architecture}}' "$base_image" 2>/dev/null || true)
want_arch=$(cf_platform_arch "$platform") || exit 2
if [[ -n $image_arch && $image_arch != "$want_arch" ]]; then
    echo "base image architecture mismatch: ${base_image} is ${image_arch}, requested ${platform}" >&2
    echo "load a matching base image, or set CF_PLATFORM=linux/${image_arch}" >&2
    exit 2
fi

if docker build --help 2>&1 | grep -q -- '--build-context'; then
    DOCKER_BUILDKIT=${DOCKER_BUILDKIT:-1} docker build --pull=false --network=none \
        --platform "$platform" \
        "${label_args[@]}" \
        -f "$here/Dockerfile" \
        --build-context cloudfile_dist="$dist" \
        --build-arg CLOUDFILE_BASE="$base_image" \
        --build-arg server_version="${version}" \
        -t "${image}" \
        "$repo_root"
else
    # Docker 18.09 has no named build contexts. Stage only the runtime assets
    # and the selected distribution, then use an equivalent COPY instruction.
    context=$(mktemp -d "$repo_root/build/cloudfile_14.0/.docker-context.XXXXXX")
    trap 'rm -rf "$context"' EXIT
    mkdir -p "$context/scripts"
    cp -a "$repo_root/scripts/scripts_14.0" "$context/scripts/"
    cp -a "$repo_root/scripts/scripts_cf14.0" "$context/scripts/"
    cp -a "$repo_root/services" "$context/services"
    cp -a "$dist" "$context/cloudfile_dist"
    sed 's|COPY --from=cloudfile_dist \. |COPY cloudfile_dist |' \
        "$here/Dockerfile" > "$context/Dockerfile"
    docker build --pull=false --network=none \
        "${label_args[@]}" \
        --build-arg CLOUDFILE_BASE="$base_image" \
        --build-arg server_version="${version}" \
        -t "$image" "$context"
fi

bash "$repo_root/tests/test-image-schema.sh" "$image"
python3 "$repo_root/build/cloudfile_14.0/build_receipt.py" image "$receipt" "$image"
echo ''
echo "Built ${image}"
