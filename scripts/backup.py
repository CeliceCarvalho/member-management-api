"""Executado pelo backup.sh dentro do container da API, usando seu SDK OCI."""

import hashlib
import json
import os
import shutil
import sys
import tempfile
import uuid
from datetime import datetime, timezone

import oci


def inventory(client, namespace, bucket):
    objects = []
    start = None
    while True:
        page = client.list_objects(
            namespace, bucket, prefix="members/", fields="name,size,etag", start=start
        ).data
        objects.extend(
            {"name": item.name, "size": item.size, "etag": item.etag}
            for item in page.objects
        )
        start = page.next_start_with
        if not start:
            return sorted(objects, key=lambda item: item["name"])


def upload_file(client, namespace, bucket, name, file, content_type):
    file.seek(0)
    digest = hashlib.file_digest(file, "sha256").hexdigest()
    size = os.fstat(file.fileno()).st_size
    file.seek(0)
    client.put_object(
        namespace, bucket, name, file, content_length=size,
        content_type=content_type, if_none_match="*",
    )
    return {"name": name, "size": size, "sha256": digest}


def main():
    mode, target_bucket, target_region = sys.argv[1:]
    if mode not in ("inventory", "upload"):
        raise ValueError("Modo de backup invalido.")
    namespace = os.environ["OCI_NAMESPACE"]
    source_bucket = os.environ["OCI_BUCKET_NAME"]
    source_region = os.environ["OCI_REGION"]
    target_region = target_region or source_region
    if target_bucket == source_bucket:
        raise ValueError("O destino deve ser diferente do bucket de fotos.")

    signer = oci.auth.signers.InstancePrincipalsSecurityTokenSigner()
    source = oci.object_storage.ObjectStorageClient(
        config={"region": source_region}, signer=signer,
    )
    target = oci.object_storage.ObjectStorageClient(
        config={"region": target_region}, signer=signer,
    )
    bucket = target.get_bucket(namespace, target_bucket).data
    if bucket.public_access_type != "NoPublicAccess":
        raise ValueError("O bucket de backup precisa ser privado (NoPublicAccess).")
    if bucket.storage_tier != "Standard":
        raise ValueError("Use um bucket Standard para permitir restauracao imediata.")

    if mode == "inventory":
        print(json.dumps({
            "namespace": namespace, "source_bucket": source_bucket,
            "source_region": source_region,
            "started_at": datetime.now(timezone.utc).isoformat(),
            "photos": inventory(source, namespace, source_bucket),
        }))
        return

    snapshot = json.loads(sys.stdin.buffer.readline())
    if (snapshot["namespace"], snapshot["source_bucket"], snapshot["source_region"]) != (
        namespace, source_bucket, source_region
    ):
        raise ValueError("A origem mudou entre o inventario e o envio.")
    prefix = "member-management/" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ-") + uuid.uuid4().hex
    print(f"Enviando backup: {target_bucket}/{prefix}", flush=True)
    files = []
    with tempfile.TemporaryFile() as dump:
        shutil.copyfileobj(sys.stdin.buffer, dump)
        dump.seek(0)
        if dump.read(5) != b"PGDMP":
            raise ValueError("Dump PostgreSQL invalido.")
        files.append(upload_file(target, namespace, target_bucket,
                                 f"{prefix}/database.dump", dump, "application/octet-stream"))

    for photo in snapshot["photos"]:
        response = source.get_object(namespace, source_bucket, photo["name"], if_match=photo["etag"])
        try:
            with tempfile.TemporaryFile() as file:
                shutil.copyfileobj(response.data.raw, file)
                if file.tell() != photo["size"]:
                    raise ValueError(f"Download incompleto: {photo['name']}")
                files.append(upload_file(target, namespace, target_bucket,
                                         f"{prefix}/photos/{photo['name']}", file,
                                         response.headers.get("content-type", "application/octet-stream")))
        finally:
            response.data.close()

    if inventory(source, namespace, source_bucket) != snapshot["photos"]:
        raise RuntimeError("As fotos mudaram durante o backup. Execute novamente.")
    # Este manifesto e o marcador de conclusao; prefixos sem ele sao incompletos.
    snapshot.update({
        "format_version": 1, "target_bucket": target_bucket, "target_region": target_region,
        "completed_at": datetime.now(timezone.utc).isoformat(), "files": files,
    })
    target.put_object(namespace, target_bucket, f"{prefix}/COMPLETE.json",
                      json.dumps(snapshot, ensure_ascii=False, indent=2).encode(),
                      content_type="application/json", if_none_match="*")
    print(f"Backup concluido: {target_bucket}/{prefix} ({len(snapshot['photos'])} fotos)")


if __name__ == "__main__":
    main()
