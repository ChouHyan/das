import os
import xml.etree.ElementTree as ET


def add_images_to_qrc():
    """
    遍历styles/images_classic目录下的所有文件，将它们添加到resources.qrc文件的
    <qresource prefix="/images_classic">节点下。
    """
    # 获取images_classic目录的路径
    images_dir = os.path.join("assets", "styles", "images_classic")

    # 检查目录是否存在
    if not os.path.exists(images_dir):
        print(f"错误：目录 {images_dir} 不存在")
        return

    # 获取resources.qrc文件的路径
    qrc_path = "assets/resources.qrc"

    # 检查qrc文件是否存在
    if not os.path.exists(qrc_path):
        print(f"错误：文件 {qrc_path} 不存在")
        return

    try:
        # 解析XML文件
        tree = ET.parse(qrc_path)
        root = tree.getroot()

        # 查找或创建<qresource prefix="/images_classic">节点
        qresource = None
        for res in root.findall("qresource"):
            if res.get("prefix") == "/images_classic":
                qresource = res
                break

        if qresource is None:
            qresource = ET.SubElement(root, "qresource", {"prefix": "/images_classic"})

        # 获取已存在的文件别名，避免重复添加
        existing_aliases = set()
        for file_elem in qresource.findall("file"):
            alias = file_elem.get("alias")
            if alias:
                existing_aliases.add(alias)

        # 遍历images_classic目录下的所有文件
        added_count = 0
        for filename in os.listdir(images_dir):
            file_path = os.path.join(images_dir, filename)

            # 确保是文件而不是目录
            if os.path.isfile(file_path):
                # 如果文件别名不存在，则添加
                if filename not in existing_aliases:
                    # 创建相对路径
                    rel_path = os.path.join("styles", "images_classic", filename)

                    # 添加到qresource节点
                    file_elem = ET.SubElement(qresource, "file", {"alias": filename})
                    file_elem.text = rel_path
                    added_count += 1

        # 保存修改后的XML文件
        # 添加换行符到每个<file>元素后面
        ET.register_namespace("", "")
        xml_str = ET.tostring(root, encoding="utf-8").decode("utf-8")
        xml_str = xml_str.replace("</file>", "</file>\n")

        with open(qrc_path, "w", encoding="utf-8") as f:
            f.write("<?xml version='1.0' encoding='utf-8'?>\n")
            f.write(xml_str)

        print(f"成功添加了 {added_count} 个文件到 {qrc_path}")

    except Exception as e:
        print(f"处理文件时出错：{str(e)}")


if __name__ == "__main__":
    add_images_to_qrc()
