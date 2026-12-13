"""Tarea programada: intenta crear la instancia si aun no existe.

Lee todo de variables de entorno (secrets del repo). No imprime IDs, IPs
ni nombres de red, porque los logs del repo son publicos.
"""
import os
import sys
import time

import oci

NOMBRE = "polybot"
FORMA = "VM.Standard.A1.Flex"
INTENTOS = int(os.environ.get("INTENTOS", "2"))
ESPERA = int(os.environ.get("ESPERA", "120"))


def log(msg):
    print(time.strftime("[%H:%M:%S] ") + msg, flush=True)


def salida(nombre, valor):
    ruta = os.environ.get("GITHUB_OUTPUT")
    if ruta:
        with open(ruta, "a") as f:
            f.write(f"{nombre}={valor}\n")


def main():
    config = {
        "user": os.environ["OCI_USER"].strip(),
        "fingerprint": os.environ["OCI_FINGERPRINT"].strip(),
        "tenancy": os.environ["OCI_TENANCY"].strip(),
        "region": os.environ["OCI_REGION"].strip(),
        "key_content": os.environ["OCI_KEY"],
    }
    oci.config.validate_config(config)
    compute = oci.core.ComputeClient(config)
    network = oci.core.VirtualNetworkClient(config)
    identity = oci.identity.IdentityClient(config)
    tenancy = config["tenancy"]

    for inst in compute.list_instances(tenancy, display_name=NOMBRE).data:
        if inst.lifecycle_state not in ("TERMINATED", "TERMINATING"):
            log(f"Ya existe ({inst.lifecycle_state}). Nada que hacer.")
            salida("lista", "si")
            return

    ad = identity.list_availability_domains(tenancy).data[0].name
    subred = None
    for vcn in network.list_vcns(tenancy).data:
        if vcn.lifecycle_state != "AVAILABLE":
            continue
        for s in network.list_subnets(tenancy, vcn_id=vcn.id).data:
            if s.lifecycle_state == "AVAILABLE" and not s.prohibit_public_ip_on_vnic:
                subred = s
                break
        if subred:
            break
    if subred is None:
        log("No hay subred publica.")
        sys.exit(1)

    imagenes = compute.list_images(
        tenancy, operating_system="Canonical Ubuntu", shape=FORMA,
        sort_by="TIMECREATED", sort_order="DESC").data
    imagenes = [i for i in imagenes if "24.04" in (i.operating_system_version or "")] or imagenes
    imagen = ([i for i in imagenes if "Minimal" not in i.display_name] or imagenes)[0]

    detalles = oci.core.models.LaunchInstanceDetails(
        compartment_id=tenancy,
        availability_domain=ad,
        display_name=NOMBRE,
        shape=FORMA,
        shape_config=oci.core.models.LaunchInstanceShapeConfigDetails(
            ocpus=float(os.environ.get("OCPUS", "1")),
            memory_in_gbs=float(os.environ.get("MEMORIA", "6"))),
        source_details=oci.core.models.InstanceSourceViaImageDetails(
            image_id=imagen.id, boot_volume_size_in_gbs=50),
        create_vnic_details=oci.core.models.CreateVnicDetails(
            subnet_id=subred.id, assign_public_ip=True),
        metadata={"ssh_authorized_keys": os.environ["SSH_PUB"].strip()},
    )

    for n in range(1, INTENTOS + 1):
        try:
            compute.launch_instance(detalles)
        except oci.exceptions.ServiceError as e:
            if e.status == 429:
                log(f"Intento {n}: limite de pedidos (429). Termino esta corrida.")
                return
            if e.status in (500, 503) or "capacity" in (e.message or "").lower():
                log(f"Intento {n}: sin capacidad ({e.status}).")
                if n < INTENTOS:
                    time.sleep(ESPERA)
                continue
            log(f"Intento {n}: error {e.status} {e.code}.")
            sys.exit(1)
        except Exception as e:  # red, etc.
            log(f"Intento {n}: fallo de conexion ({type(e).__name__}).")
            if n < INTENTOS:
                time.sleep(ESPERA)
            continue
        log(f"Intento {n}: CREADA.")
        salida("lista", "si")
        return


if __name__ == "__main__":
    main()
