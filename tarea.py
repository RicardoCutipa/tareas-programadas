"""Tarea programada: intenta crear la instancia si aun no existe.

Lee todo de variables de entorno (secrets del repo). No imprime IDs, IPs
ni nombres de red, porque los logs del repo son publicos.
"""
import os
import sys
import time

import oci

import aviso

NOMBRE = "polybot"
FORMA = "VM.Standard.A1.Flex"
MINUTOS = float(os.environ.get("MINUTOS") or "60")
ESPERA = int(os.environ.get("ESPERA", "120"))


def log(msg):
    print(time.strftime("[%H:%M:%S] ") + msg, flush=True)


def salida(nombre, valor):
    ruta = os.environ.get("GITHUB_OUTPUT")
    if ruta:
        with open(ruta, "a") as f:
            f.write(f"{nombre}={valor}\n")


def ya_existe(compute, tenancy):
    for inst in compute.list_instances(tenancy, display_name=NOMBRE).data:
        if inst.lifecycle_state not in ("TERMINATED", "TERMINATING"):
            log(f"Ya existe ({inst.lifecycle_state}). Nada que hacer.")
            salida("lista", "si")
            aviso.enviar("✅ La VM ya existe. Dejo de intentar.")
            return True
    return False


def avisar_creada(compute, network, tenancy, inst_id):
    """Espera hasta 10 min a que arranque y manda la IP solo por Telegram."""
    aviso.enviar("✅ ¡VM creada! Está arrancando; en unos minutos te mando la IP.")
    for _ in range(40):
        try:
            if compute.get_instance(inst_id).data.lifecycle_state == "RUNNING":
                for att in compute.list_vnic_attachments(tenancy, instance_id=inst_id).data:
                    ip = network.get_vnic(att.vnic_id).data.public_ip
                    if ip:
                        aviso.enviar(f"🟢 La VM está encendida.\nIP: {ip}")
                        return
        except Exception as e:
            log(f"Esperando arranque ({type(e).__name__}).")
        time.sleep(15)
    aviso.enviar("⚠️ La VM se creó, pero no pude leer la IP. Revísala en la consola.")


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

    if ya_existe(compute, tenancy):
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

    fin = time.monotonic() + MINUTOS * 60
    n = 0
    revisar = False
    while True:
        n += 1
        espera = ESPERA
        try:
            # Tras un corte de red el pedido pudo haber entrado: no duplicar.
            if revisar and ya_existe(compute, tenancy):
                return
            revisar = False
            inst = compute.launch_instance(detalles).data
            log(f"Intento {n}: CREADA.")
            salida("lista", "si")
            avisar_creada(compute, network, tenancy, inst.id)
            return
        except oci.exceptions.ServiceError as e:
            if e.status == 429:
                espera = ESPERA * 2
                log(f"Intento {n}: limite de pedidos (429).")
            elif "capacity" in (e.message or "").lower():
                log(f"Intento {n}: sin capacidad ({e.status}).")
            elif e.status >= 500:
                revisar = True
                log(f"Intento {n}: error temporal del servicio ({e.status}).")
            else:
                log(f"Intento {n}: error {e.status} {e.code}.")
                sys.exit(1)
        except Exception as e:  # red, etc.
            revisar = True
            log(f"Intento {n}: fallo de conexion ({type(e).__name__}).")
        if time.monotonic() + espera > fin:
            log(f"Fin de la corrida: {n} intentos.")
            return
        time.sleep(espera)


if __name__ == "__main__":
    main()
